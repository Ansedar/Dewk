"""End-to-end storage tests: decode the PDF sample, store it, query it back.

Run directly:   python tests/test_store.py
Or with pytest: pytest tests/test_store.py
"""
import os
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dewkAnalysis import detect_events, oot_readings
from dewkInterpreter import Interpreter
from dewkdb import DewkDB
from test_decode import SAMPLE_BYTES, EXPECTED_CH1T, EXPECTED_CH1H


def _paths():
    fd, loo = tempfile.mkstemp(suffix=".loo")
    with os.fdopen(fd, "wb") as f:
        f.write(SAMPLE_BYTES)
    db = tempfile.mktemp(suffix=".db")
    return loo, db


def _cleanup(loo, db):
    for p in (loo, db, db + "-wal", db + "-shm"):
        if os.path.exists(p):
            os.remove(p)


def test_store_and_query():
    loo, db_path = _paths()
    try:
        with Interpreter(loo) as interp:
            interp.start()
            blocks = list(interp.to_db_blocks())

        db = DewkDB(db_path)
        offered = db.store_blocks(iter(blocks))
        assert offered == len(EXPECTED_CH1T), f"expected {len(EXPECTED_CH1T)} rows, offered {offered}"

        # Idempotency: importing the same data again inserts nothing new.
        db.store_blocks(iter(blocks))
        total = db.cur.execute("SELECT COUNT(*) AS n FROM Records").fetchone()["n"]
        assert total == len(EXPECTED_CH1T), f"re-import duplicated rows: {total}"

        # Instrument + one active sensor (sensor 2 had no data -> skipped).
        assert db.cur.execute("SELECT COUNT(*) AS n FROM Instrument").fetchone()["n"] == 1
        assert db.cur.execute("SELECT COUNT(*) AS n FROM Sensor").fetchone()["n"] == 1

        # Verify the joined values + timestamps come back exactly.
        rows = db.get_all_data_lines(
            db.get_readings("2003-07-07 00:00:00", "2003-07-07 23:59:59"))
        assert len(rows) == len(EXPECTED_CH1T)

        # columns: reading_ts, instrument, channel, nickname, serial, temp, hum, interval
        first = rows[0]
        assert first[0] == "2003-07-07 07:55:00"
        assert abs(first[5] - EXPECTED_CH1T[0]) < 1e-9
        assert abs(first[6] - EXPECTED_CH1H[0]) < 1e-9
        assert first[7] == 300  # interval code 0x08 -> 300 s

        temps = [r[5] for r in rows]
        hums = [r[6] for r in rows]
        assert all(abs(a - b) < 1e-9 for a, b in zip(temps, EXPECTED_CH1T))
        assert all(abs(a - b) < 1e-9 for a, b in zip(hums, EXPECTED_CH1H))

        # Timestamps step by the 300 s interval.
        assert rows[1][0] == "2003-07-07 08:00:00"
        assert rows[-1][0] == "2003-07-07 08:25:00"

        db.con.close()
    finally:
        _cleanup(loo, db_path)


def _no_sensor_block():
    """One block: a real sensor on ch1, nothing plugged into ch2.

    The DewK logs its constant sentinel (1.27 C / 12.7 %) for the empty
    channel and reports no model or serial for it.
    """
    return {
        "instrument": {"model": "1620", "serial": "INST-A", "version": "1.0"},
        "sensors": [
            {"channel": "1", "model": "2626-S", "serial": "SN-001",
             "nickname": "LAB-1", "temperature": [22.0, 22.1, 22.2],
             "humidity": [40.0, 40.1, 40.2]},
            {"channel": "2", "model": "", "serial": "", "nickname": "",
             "temperature": [1.27] * 3, "humidity": [12.7] * 3},
        ],
        "interval": 300,
        "start": datetime(2024, 3, 4, 8, 0, 0),
    }


def test_no_sensor_readings_are_kept():
    """A channel with nothing plugged in must still be recorded.

    Discarding these used to make an unplugged period vanish from the database
    entirely, so it resurfaced later only as an unexplained gap.
    """
    db_path = tempfile.mktemp(suffix=".db")
    db = DewkDB(db_path)
    try:
        offered = db.store_blocks(iter([_no_sensor_block()]))
        assert offered == 6, f"both channels should be stored, offered {offered}"

        rows = db.get_all_data_lines(
            db.get_readings("2024-03-01 00:00:00", "2024-03-31 23:59:59"))
        blank = [r for r in rows if not r[4]]  # column 4 is the sensor serial
        assert len(blank) == 3, "the no-sensor readings should be queryable"
        assert all(r[3] == "(no sensor)" for r in blank), \
            "they should be labelled so the table makes sense"

        # ...and reported as a disconnection, never as a temperature excursion.
        events = detect_events(rows, temp_limits=(20.0, 26.0),
                               hum_limits=(30.0, 50.0), temp_unit="C")
        types = {e["type"] for e in events}
        assert "No sensor" in types, f"expected a No sensor event, got {types}"
        assert "Temp OOT" not in types, \
            "the 1.27 C sentinel must not be reported as an excursion"

        # The deviation chart must not list them either.
        assert oot_readings(rows, temp_limits=(20.0, 26.0),
                            hum_limits=(30.0, 50.0), temp_unit="C") == []
    finally:
        db.close()
        _cleanup(db_path, db_path)


def test_no_sensor_readings_can_still_be_dropped():
    """The old discard-at-import behaviour stays available as a preference."""
    db_path = tempfile.mktemp(suffix=".db")
    db = DewkDB(db_path)
    try:
        offered = db.store_blocks(iter([_no_sensor_block()]), keep_no_sensor=False)
        assert offered == 3, f"only the real sensor should be stored, got {offered}"
    finally:
        db.close()
        _cleanup(db_path, db_path)


def test_event_causes_round_trip():
    db_path = tempfile.mktemp(suffix=".db")
    db = DewkDB(db_path)
    try:
        db.set_event_causes({"k1": "Chiller offline", "k2": "Door propped open"})
        assert db.get_event_causes(["k1"]) == {"k1": ("Chiller offline", "manual")}
        assert len(db.get_event_causes()) == 2
        assert db.get_event_causes(["missing"]) == {}

        # Re-attributing overwrites rather than accumulating.
        db.set_event_causes({"k1": "Actually a power cut"}, source="ai")
        assert db.get_event_causes(["k1"]) == {"k1": ("Actually a power cut", "ai")}

        # A blank cause removes the stored answer.
        db.set_event_causes({"k1": ""})
        assert "k1" not in db.get_event_causes()

        assert db.clear_event_causes() == 1
        assert db.get_event_causes() == {}
    finally:
        db.close()
        _cleanup(db_path, db_path)


if __name__ == "__main__":
    test_store_and_query()
    print("store + query: OK")
    test_no_sensor_readings_are_kept()
    print("no-sensor readings kept: OK")
    test_no_sensor_readings_can_still_be_dropped()
    print("no-sensor readings droppable: OK")
    test_event_causes_round_trip()
    print("event causes: OK")
    print("All storage tests passed.")

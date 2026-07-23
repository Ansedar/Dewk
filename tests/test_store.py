"""End-to-end storage tests: decode the PDF sample, store it, query it back.

Run directly:   python tests/test_store.py
Or with pytest: pytest tests/test_store.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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


if __name__ == "__main__":
    test_store_and_query()
    print("store + query: OK")
    print("All storage tests passed.")

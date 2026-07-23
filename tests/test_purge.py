"""Data-retention (purge) and backup tests.

Run directly:   python tests/test_purge.py
Or with pytest: pytest tests/test_purge.py
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dewkdb import DewkDB


def _block(start, temps):
    """A minimal interpreter-style block with one active ch1 sensor."""
    return {
        "instrument": {"model": "1620", "serial": "INSTR-1", "version": "1.0"},
        "sensors": [
            {"channel": "1", "model": "5615", "serial": "SEN-1", "nickname": "Lab-1",
             "temperature": temps, "humidity": []},
            {"channel": "2", "model": "", "serial": "", "nickname": "",
             "temperature": [], "humidity": []},
        ],
        "interval": 3600,
        "start": start,
    }


def _fresh_db():
    path = tempfile.mktemp(suffix=".db")
    db = DewkDB(path)
    # Old readings (year 2000) + recent readings (yesterday).
    db.store_blocks(iter([_block(datetime(2000, 1, 1, 0, 0, 0), [1.0, 2.0, 3.0])]))
    recent = datetime.now() - timedelta(days=1)
    db.store_blocks(iter([_block(recent, [4.0, 5.0])]))
    return db, path


def _cleanup(db, path):
    db.close()
    for p in (path, path + "-wal", path + "-shm"):
        if os.path.exists(p):
            os.remove(p)


def _count(db):
    return db.cur.execute("SELECT COUNT(*) AS n FROM Records").fetchone()["n"]


def test_purge_older_than():
    db, path = _fresh_db()
    try:
        assert _count(db) == 5
        removed = db.purge_older_than(30)
        assert removed == 3, f"expected 3 old rows removed, got {removed}"
        assert _count(db) == 2
        # days<=0 is a no-op.
        assert db.purge_older_than(0) == 0
        assert _count(db) == 2
    finally:
        _cleanup(db, path)


def test_backup_creates_usable_copy():
    db, path = _fresh_db()
    dest = tempfile.mktemp(suffix=".db")
    try:
        db.backup(dest)
        assert os.path.exists(dest)
        copy = DewkDB(dest)
        try:
            assert copy.cur.execute(
                "SELECT COUNT(*) AS n FROM Records").fetchone()["n"] == 5
        finally:
            copy.close()
    finally:
        _cleanup(db, path)
        for p in (dest, dest + "-wal", dest + "-shm"):
            if os.path.exists(p):
                os.remove(p)


if __name__ == "__main__":
    test_purge_older_than()
    test_backup_creates_usable_copy()
    print("purge + backup: OK")

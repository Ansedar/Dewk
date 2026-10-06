import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

# Nickname given to readings logged while no sensor was attached to a channel.
# The DewK still records a constant sentinel (e.g. 1.27 C / 12.7 %) in that
# case; those rows are kept so a disconnected period is visible in the data
# instead of silently missing, but they carry no sensor serial, which is how
# dewkAnalysis tells them apart from real measurements.
NO_SENSOR_NICKNAME = "(no sensor)"


class DewkDBError(Exception):
    """Raised when the database file can't be used (e.g. an incompatible schema)."""


class DewkDB:
    """SQLite storage for decoded DewK readings.

    Layout is normalized so one year of readings from ~6 instruments at
    10-15 minute intervals stays compact and queryable:

        Instrument  one row per physical 1620 reader (keyed by its serial).
        Sensor      one row per (instrument, channel, sensor serial). Carries
                    the editable device-side nickname (sensor ID).
        Records     one row per reading; the (sensor_id, reading_ts) pair is
                    unique so re-importing overlapping dumps is idempotent. The
                    configured logging interval is stored per reading so gap
                    detection can tell a real gap from a legit interval change.
    """

    SCHEMA_STATEMENTS = (
        """CREATE TABLE IF NOT EXISTS Instrument (
            instrument_id INTEGER PRIMARY KEY,
            model TEXT NOT NULL,
            serial TEXT NOT NULL UNIQUE,
            version TEXT
        )""",
        """CREATE TABLE IF NOT EXISTS Sensor (
            sensor_id INTEGER PRIMARY KEY,
            instrument_id INTEGER NOT NULL,
            channel TEXT NOT NULL,          -- '1' or '2' (which port on the reader)
            model TEXT NOT NULL,
            serial TEXT NOT NULL,
            nickname TEXT,                  -- device-side sensor ID; editable later
            UNIQUE (instrument_id, channel, serial),
            FOREIGN KEY (instrument_id) REFERENCES Instrument (instrument_id)
        )""",
        """CREATE TABLE IF NOT EXISTS Records (
            reading_id INTEGER PRIMARY KEY,
            sensor_id INTEGER NOT NULL,
            reading_ts TEXT NOT NULL,       -- 'YYYY-MM-DD HH:MM:SS'
            temperature REAL,
            humidity REAL,
            interval INTEGER,               -- configured seconds between readings
            UNIQUE (sensor_id, reading_ts),
            FOREIGN KEY (sensor_id) REFERENCES Sensor (sensor_id)
        )""",
        """CREATE TABLE IF NOT EXISTS EventCause (
            event_key TEXT PRIMARY KEY,     -- dewkCauses.event_key(): identifies
                                            -- the event by sensor + window, so a
                                            -- typed reason survives re-running
                                            -- the report over another range
            cause TEXT NOT NULL,
            source TEXT NOT NULL,           -- 'manual' | 'ai'
            noted_ts TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS InstrumentAlias (
            serial TEXT PRIMARY KEY,        -- instrument (reader) serial; not a
                                            -- foreign key, so an alias can be set
                                            -- before that reader's first download
            alias TEXT NOT NULL
        )""",
        "CREATE INDEX IF NOT EXISTS idx_sensor_instrument ON Sensor(instrument_id)",
        "CREATE INDEX IF NOT EXISTS idx_reading_sensor_ts ON Records(sensor_id, reading_ts)",
        "CREATE INDEX IF NOT EXISTS idx_reading_ts ON Records(reading_ts)",
    )

    def __init__(self, filename: str = "dewkDefaultDB.db"):
        self.filename = filename
        self._instrument_ids = {}
        self._sensor_ids = {}
        self.cur, self.con = self._open_connection()

    def _open_connection(self):
        con = sqlite3.connect(self.filename)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("PRAGMA journal_mode = WAL")
        con.execute("PRAGMA synchronous = NORMAL")
        cur = con.cursor()
        # Always ensure the schema exists. sqlite3.connect() creates the file the
        # moment it connects, so a run that died before committing its tables
        # would leave a real-but-empty file; keying schema creation off "does the
        # file exist" then skipped setup forever. IF NOT EXISTS makes this safe to
        # run every time, whether the DB is brand new or already set up.
        self._ensure_schema(cur, con)
        return cur, con

    def _ensure_schema(self, cur, con):
        self._reject_legacy_schema(cur)
        for statement in self.SCHEMA_STATEMENTS:
            cur.execute(statement)
        con.commit()

    def _reject_legacy_schema(self, cur):
        """Fail clearly if the file holds the old, incompatible flat schema.

        Pre-rework databases stored everything in a single flat 'records' table
        (columns IMod, ISN, S1Temp, ...). SQLite identifiers are case-insensitive,
        so 'CREATE TABLE IF NOT EXISTS Records' would silently match that table
        and leave the wrong columns in place -- inserts would then fail deep in
        store_blocks. Detect it up front and say what to do about it.
        """
        row = cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND lower(name)='records'"
        ).fetchone()
        if row is None:
            return
        columns = {c[1].lower() for c in cur.execute(f'PRAGMA table_info("{row[0]}")')}
        if "sensor_id" not in columns:
            raise DewkDBError(
                f"'{self.filename}' uses an old, incompatible database format "
                f"(a flat '{row[0]}' table from a previous version of Dewk). "
                f"Move that file aside (or delete it) so a fresh database can be "
                f"created, then retry."
            )

    @staticmethod
    def todaysdate():
        return datetime.now().strftime("%Y-%m-%d")

    # ---- upserts (cached per connection) -----------------------------------
    def _upsert_instrument(self, model, serial, version):
        cached = self._instrument_ids.get(serial)
        if cached is not None:
            return cached
        self.cur.execute(
            "INSERT INTO Instrument (model, serial, version) VALUES (?, ?, ?) "
            "ON CONFLICT(serial) DO UPDATE SET model=excluded.model, version=excluded.version",
            (model, serial, version),
        )
        instrument_id = self.cur.execute(
            "SELECT instrument_id FROM Instrument WHERE serial = ?", (serial,)
        ).fetchone()["instrument_id"]
        self._instrument_ids[serial] = instrument_id
        return instrument_id

    def _upsert_sensor(self, instrument_id, channel, model, serial, nickname):
        key = (instrument_id, channel, serial)
        cached = self._sensor_ids.get(key)
        if cached is not None:
            return cached
        self.cur.execute(
            "INSERT INTO Sensor (instrument_id, channel, model, serial, nickname) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(instrument_id, channel, serial) DO UPDATE SET "
            "model=excluded.model, nickname=excluded.nickname",
            (instrument_id, channel, model, serial, nickname),
        )
        sensor_id = self.cur.execute(
            "SELECT sensor_id FROM Sensor WHERE instrument_id=? AND channel=? AND serial=?",
            (instrument_id, channel, serial),
        ).fetchone()["sensor_id"]
        self._sensor_ids[key] = sensor_id
        return sensor_id

    # ---- bulk import -------------------------------------------------------
    @staticmethod
    def _expand_readings(sensor_id, start, interval, temperature, humidity):
        """Expand a block's parallel temp/humidity lists into per-timestamp rows.

        The i-th reading was taken at start + i*interval seconds.
        """
        temperature = temperature or []
        humidity = humidity or []
        n = max(len(temperature), len(humidity))
        rows = []
        for i in range(n):
            reading_ts = (start + timedelta(seconds=interval * i)).strftime("%Y-%m-%d %H:%M:%S")
            t = temperature[i] if i < len(temperature) else None
            h = humidity[i] if i < len(humidity) else None
            rows.append((sensor_id, reading_ts, t, h, interval))
        return rows

    def store_blocks(self, blocks, keep_no_sensor=True):
        """Store an iterable of interpreter blocks (see Interpreter.to_db_blocks).

        keep_no_sensor : store readings logged while no sensor was attached to
                         the channel (the DewK's constant sentinel). Kept by
                         default so a disconnected period stays visible in the
                         data rather than turning into an unexplained gap later;
                         pass False to drop them at import as older versions did.

        Returns the number of reading rows offered to the DB (duplicates are
        ignored on insert, so this is an upper bound on new rows).
        """
        rows = []
        for block in blocks:
            instrument_id = self._upsert_instrument(**block["instrument"])
            for sensor in block["sensors"]:
                temperature = sensor.get("temperature") or []
                humidity = sensor.get("humidity") or []
                if not temperature and not humidity:
                    continue  # channel not recording -> don't create a phantom sensor
                no_sensor = not sensor["model"] and not sensor["serial"]
                if no_sensor and not keep_no_sensor:
                    continue
                nickname = NO_SENSOR_NICKNAME if no_sensor else sensor["nickname"]
                sensor_id = self._upsert_sensor(
                    instrument_id, sensor["channel"], sensor["model"],
                    sensor["serial"], nickname,
                )
                rows.extend(self._expand_readings(
                    sensor_id, block["start"], block["interval"], temperature, humidity
                ))

        if rows:
            self.cur.executemany(
                "INSERT OR IGNORE INTO Records "
                "(sensor_id, reading_ts, temperature, humidity, interval) "
                "VALUES (?, ?, ?, ?, ?)",
                rows,
            )
        self.con.commit()
        return len(rows)

    # ---- queries -----------------------------------------------------------
    READING_COLUMNS = (
        "reading_ts", "instrument", "channel", "nickname", "serial",
        "temperature", "humidity", "interval",
    )

    def get_readings(self, start, end, nickname=None, serial=None):
        """Return a cursor of joined readings in READING_COLUMNS order.

        start / end : 'YYYY-MM-DD HH:MM:SS' bounds (inclusive).
        nickname    : optional sensor-ID substring filter.
        serial      : optional sensor serial substring filter.
        """
        sql = [
            "SELECT r.reading_ts, i.serial AS instrument, s.channel, s.nickname, "
            "       s.serial, r.temperature, r.humidity, r.interval "
            "FROM Records r "
            "JOIN Sensor s ON s.sensor_id = r.sensor_id "
            "JOIN Instrument i ON i.instrument_id = s.instrument_id "
            "WHERE r.reading_ts >= ? AND r.reading_ts <= ?"
        ]
        params = [start, end]
        if nickname:
            sql.append("AND s.nickname LIKE ?")
            params.append(f"%{nickname}%")
        if serial:
            sql.append("AND s.serial LIKE ?")
            params.append(f"%{serial}%")
        sql.append("ORDER BY s.serial, s.channel, r.reading_ts")
        return self.cur.execute(" ".join(sql), params)

    # Column order returned by list_sensors(), for the roster view header.
    SENSOR_COLUMNS = (
        "Instrument", "Ch", "Sensor ID", "Serial", "Model",
        "Readings", "First seen", "Last seen",
    )

    def list_sensors(self):
        """Return a cursor of every known sensor with its reading stats.

        One row per (instrument, channel, sensor serial), in SENSOR_COLUMNS
        order, including the number of stored readings and the first/last
        timestamps. A LEFT JOIN keeps sensors that exist but have no readings.
        """
        return self.cur.execute(
            "SELECT i.serial AS instrument, s.channel, s.nickname, s.serial, "
            "       s.model, COUNT(r.reading_id) AS n_readings, "
            "       MIN(r.reading_ts) AS first_seen, MAX(r.reading_ts) AS last_seen "
            "FROM Sensor s "
            "JOIN Instrument i ON i.instrument_id = s.instrument_id "
            "LEFT JOIN Records r ON r.sensor_id = s.sensor_id "
            "GROUP BY s.sensor_id "
            "ORDER BY i.serial, s.channel"
        )

    # ---- instrument aliases ------------------------------------------------
    def list_instrument_serials(self):
        """Serials of every instrument (reader) on record, sorted."""
        rows = self.cur.execute(
            "SELECT serial FROM Instrument ORDER BY serial").fetchall()
        return [r["serial"] for r in rows]

    def get_instrument_aliases(self):
        """Return {instrument serial: alias}."""
        rows = self.cur.execute(
            "SELECT serial, alias FROM InstrumentAlias").fetchall()
        return {r["serial"]: r["alias"] for r in rows}

    def set_instrument_aliases(self, aliases):
        """Replace every stored alias with {serial: alias}.

        Blank serials or aliases are skipped, so clearing an alias in the
        dialog removes it. Returns the number stored.
        """
        clean = {str(k).strip(): str(v).strip()
                 for k, v in aliases.items()
                 if k is not None and v is not None
                 and str(k).strip() and str(v).strip()}
        self.cur.execute("DELETE FROM InstrumentAlias")
        self.cur.executemany(
            "INSERT INTO InstrumentAlias (serial, alias) VALUES (?, ?)",
            clean.items())
        self.con.commit()
        return len(clean)

    # ---- event causes ------------------------------------------------------
    def get_event_causes(self, keys=None):
        """Return {event_key: (cause, source)} for `keys`, or for everything.

        Feeds dewkCauses.annotate() as its `overrides` argument.
        """
        if keys is None:
            rows = self.cur.execute(
                "SELECT event_key, cause, source FROM EventCause").fetchall()
            return {r["event_key"]: (r["cause"], r["source"]) for r in rows}
        keys = list(keys)
        if not keys:
            return {}
        out = {}
        # Chunked to stay clear of SQLite's variable limit on a long report.
        for i in range(0, len(keys), 500):
            chunk = keys[i:i + 500]
            placeholders = ",".join("?" * len(chunk))
            rows = self.cur.execute(
                f"SELECT event_key, cause, source FROM EventCause "
                f"WHERE event_key IN ({placeholders})", chunk).fetchall()
            out.update({r["event_key"]: (r["cause"], r["source"]) for r in rows})
        return out

    def set_event_causes(self, causes, source="manual"):
        """Store {event_key: cause}; a blank cause deletes the stored one.

        Returns the number of keys written. Re-attributing an event overwrites
        the previous answer rather than accumulating history — the report only
        ever shows one reason per event.
        """
        written = 0
        noted = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for key, cause in causes.items():
            if cause is None or not str(cause).strip():
                self.cur.execute("DELETE FROM EventCause WHERE event_key = ?", (key,))
                continue
            self.cur.execute(
                "INSERT INTO EventCause (event_key, cause, source, noted_ts) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(event_key) DO UPDATE SET "
                "cause=excluded.cause, source=excluded.source, noted_ts=excluded.noted_ts",
                (key, str(cause).strip(), source, noted),
            )
            written += 1
        self.con.commit()
        return written

    def clear_event_causes(self):
        """Delete every stored cause; returns how many were removed."""
        cur = self.cur.execute("DELETE FROM EventCause")
        self.con.commit()
        return cur.rowcount

    # ---- maintenance -------------------------------------------------------
    def purge_older_than(self, days):
        """Delete readings older than `days` days; return the count removed.

        Sensor rows left with no remaining readings are cleaned up too, so the
        roster does not accumulate phantom entries. `days` <= 0 is a no-op (the
        'never purge' setting). This is permanent — callers should confirm and
        recommend a backup first.
        """
        try:
            days = int(days)
        except (TypeError, ValueError):
            raise DewkDBError(f"Invalid retention value: {days!r}")
        if days <= 0:
            return 0
        cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        cur = self.cur.execute(
            "DELETE FROM Records WHERE reading_ts < ?", (cutoff,)
        )
        removed = cur.rowcount
        # Drop sensors that no longer have any readings.
        self.cur.execute(
            "DELETE FROM Sensor WHERE sensor_id NOT IN "
            "(SELECT DISTINCT sensor_id FROM Records)"
        )
        self.con.commit()
        # Cached ids may now point at deleted rows; clear so upserts re-resolve.
        self._sensor_ids.clear()
        return removed

    def backup(self, dest_path):
        """Copy the live database to `dest_path` using SQLite's backup API.

        Safe to call while the connection is open and in WAL mode — SQLite
        produces a consistent snapshot including uncommitted-to-disk WAL data,
        unlike a raw file copy. Returns the destination path.
        """
        dest = Path(dest_path)
        if dest.resolve() == Path(self.filename).resolve():
            raise DewkDBError("Backup destination must differ from the live database.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        backup_con = sqlite3.connect(str(dest))
        try:
            self.con.backup(backup_con)
        finally:
            backup_con.close()
        return str(dest)

    def get_all_data_lines(self, selected_data):
        return [list(row) for row in selected_data.fetchall()]

    def close(self):
        """Release the SQLite connection.

        A sqlite3 connection is bound to the thread that created it, so a
        background worker opens its own DewkDB and calls this when finished
        (see the job-runner in dewkGUI). Also used before switching databases.
        Safe to call more than once.
        """
        try:
            self.con.close()
        except Exception:
            pass


if __name__ == '__main__':
    dbdata = DewkDB()
    sel_dat = dbdata.get_readings('2023-05-01 00:00:00', '2023-05-30 23:59:59')
    print(dbdata.get_all_data_lines(sel_dat))

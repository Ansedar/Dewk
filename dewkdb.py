import sqlite3
from datetime import datetime
from pathlib import Path


class DewkDB:
    SCHEMA_STATEMENTS = (
        """CREATE TABLE Instrument (
            instrument_id INTEGER PRIMARY KEY,
            model TEXT NOT NULL,
            serial TEXT NOT NULL UNIQUE,
            version TEXT NOT NULL
        )""",
        """CREATE TABLE Sensor (
            sensor_id INTEGER PRIMARY KEY,
            instrument_id INTEGER NOT NULL,
            model TEXT NOT NULL,
            serial TEXT NOT NULL UNIQUE,
            sensor_code TEXT NOT NULL,
            UNIQUE (instrument_id, sensor_code),
            FOREIGN KEY (instrument_id) REFERENCES Instrument (instrument_id)
        )""",
        """CREATE TABLE settings_snapshot (
            settings_id INTEGER PRIMARY KEY,
            record_settings TEXT,
            alarm_settings TEXT
        )""",
        """CREATE TABLE Records (
            reading_id INTEGER PRIMARY KEY,
            sensor_id INTEGER NOT NULL,
            reading_ts TEXT NOT NULL,
            temperature REAL,
            humidity REAL,
            settings_id INTEGER,
            FOREIGN KEY (sensor_id) REFERENCES Sensor(sensor_id),
            FOREIGN KEY (settings_id) REFERENCES settings_snapshot(settings_id),
            UNIQUE (sensor_id, reading_ts)
        )""",
        "CREATE INDEX idx_sensor_instrument ON Sensor(instrument_id)",
        "CREATE INDEX idx_reading_sensor_ts ON Records(sensor_id, reading_ts)",
    )

    def __init__(self, filename: str = "dewkDefaultDB.db"):
        self.filename = filename
        self.cur, self.con = self._open_connection()

    def _open_connection(self):
        db_exists = Path(self.filename).is_file()
        print("using existing db" if db_exists else "database file exist NOT! made new one")
        con = sqlite3.connect(self.filename)
        con.row_factory = sqlite3.Row
        cur = con.cursor()
        if not db_exists:
            self._create_schema(cur, con)
        return cur, con

    def _create_schema(self, cur, con):
        for statement in self.SCHEMA_STATEMENTS:
            cur.execute(statement)
        con.commit()

    @staticmethod
    def _non_empty_items(data: dict):
        return {k: v for k, v in data.items() if v != ""}

    @staticmethod
    def _normalize_blocks(blocks):
        normalized = []
        for block in blocks:
            if isinstance(block, dict):
                normalized.append({k: v for k, v in block.items() if v != ""})
            else:
                print("Got bad data block")
        return normalized
    @staticmethod
    def get_row_data(mydic):
        return ",".join(f"'{v}'" for v in mydic.values() if v != "")
    @staticmethod
    def get_row_title(mydic):
        return ",".join(f"'{k}'" for k, v in mydic.items() if v != "")
    @staticmethod
    def get_row_keys(data):
        return data.fetchone().keys()
    @staticmethod
    def get_all_data(data):
        return data.fetchall()
    @staticmethod
    def get_data_array(data):
        return data.fetchall()
    @staticmethod
    def get_row_count(data):
        return len(data.fetchall())
    @staticmethod
    def get_col_count(data):
        row = data.fetchone()
        return len(row.keys()) if row else 0 

    def insert(self, data):
        payload = self._non_empty_items(data)
        columns = ", ".join(payload.keys())
        placeholders = ", ".join(f":{k}" for k in payload.keys())
        self.cur.execute(f"INSERT INTO Records ({columns}) VALUES ({placeholders})", payload)
        self.con.commit()

    def insert_multiple(self, interpreted_data_blocks):
        blocks = self._normalize_blocks(interpreted_data_blocks)
        if not blocks:
            return
        keys = list(blocks[0].keys())
        columns = ", ".join(keys)
        placeholders = ", ".join(f":{k}" for k in keys)
        sql = f"INSERT INTO Records ({columns}) VALUES ({placeholders})"
        self.cur.executemany(sql, [{k: b.get(k) for k in keys} for b in blocks])

    def _commit(self):
        self.con.commit()

    @staticmethod
    def todaysdate():
        return datetime.now().strftime("%Y-%m-%d")

    def get_data_range_ymd(self, start, end=None):
        end = end or self.todaysdate()
        return self.cur.execute(
            "SELECT * FROM Records WHERE date BETWEEN ? AND ? ORDER BY date",
            (start, end),
        )

    def get_all_data_lines(self, selected_data):
        return [list(row) for row in selected_data.fetchall()]


if __name__ == '__main__':
    dbdata = DewkDB()
    
    sel_dat = dbdata.get_data_range_ymd('2023-05-01', '2023-05-30')
    #sel_data = dbdata.getRowTitle(sel_dat)
    print(dbdata.get_all_data_lines(sel_dat))
    # dbdata.insert(sample)
    # dbdata.insert(sample2)

    #print(dbdata.getDBFromToDates('2023-10-13','2023-12-13'))
    # data = dbdata.getDBFromToDates('2023-10-13','2023-12-13')
    # for d in data:
        # print(d[:])
        
        
   
    # datalist = [[0]*len(one_row_data.keys())]
    # for key in one_row_data.keys():
            # print(key, "\b \b\t")
    # print("\n")
    
     
    # while one_row_data != None:
        # for everykey in one_row_data.keys():
            # print(everykey, " : ", one_row_data[everykey])
        # print("\n")
        # one_row_data = selected_data.fetchone()
        
    
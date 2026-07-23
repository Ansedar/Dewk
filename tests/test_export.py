"""Excel export tests: write a workbook to a temp file and read it back.

Run directly:   python tests/test_export.py
Or with pytest: pytest tests/test_export.py
"""
import os
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from openpyxl import load_workbook

import dewkExport


def test_export_readings_round_trip():
    headers = ["Timestamp", "Sensor ID", "Temp °F", "Humidity %"]
    rows = [
        [datetime(2026, 7, 23, 8, 0, 0), "Lab-1", 70.5, 45.0],
        [datetime(2026, 7, 23, 8, 5, 0), "Lab-1", 71.2, 44.5],
    ]
    path = tempfile.mktemp(suffix=".xlsx")
    try:
        dewkExport.export_readings(rows, headers, path,
                                   generated_at=datetime(2026, 7, 23, 9, 0, 0))
        wb = load_workbook(path)
        ws = wb.active
        # Header block lives in the first rows; data header is on row 6.
        header_vals = [ws.cell(row=6, column=c + 1).value for c in range(len(headers))]
        assert header_vals == headers
        # First data row (row 7): numeric cells stay numeric.
        assert ws.cell(row=7, column=2).value == "Lab-1"
        assert abs(ws.cell(row=7, column=3).value - 70.5) < 1e-9
        assert ws.cell(row=8, column=4).value == 44.5
    finally:
        if os.path.exists(path):
            os.remove(path)


def test_export_blank_form():
    path = tempfile.mktemp(suffix=".xlsx")
    try:
        dewkExport.export_blank_form(path, rows=5,
                                     generated_at=datetime(2026, 7, 23, 9, 0, 0))
        wb = load_workbook(path)
        ws = wb.active
        # The column header row exists and starts with "Date".
        assert ws.cell(row=6, column=1).value == "Date"
    finally:
        if os.path.exists(path):
            os.remove(path)


if __name__ == "__main__":
    test_export_readings_round_trip()
    test_export_blank_form()
    print("excel export: OK")

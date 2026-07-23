"""Excel (.xlsx) export for DewK data.

Two outputs, both built with openpyxl and free of Qt/DB imports so they can be
unit-tested against a temp file:

    export_readings()   -- the rows currently shown in the table, with a title
                           block and styled header, for archiving/sharing.
    export_blank_form() -- a printable empty log sheet a technician can fill in
                           by hand when the instrument is unavailable.
"""
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

import dewkMeta

_HEADER_FILL = PatternFill("solid", fgColor="D9E1F2")
_HEADER_FONT = Font(bold=True)
_TITLE_FONT = Font(bold=True, size=14)
_THIN = Side(style="thin", color="BFBFBF")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)


def _now_text(generated_at=None):
    stamp = generated_at or datetime.now()
    return stamp.strftime("%Y-%m-%d %H:%M:%S")


def _cell_value(value):
    """Render a table value for a spreadsheet cell.

    datetimes -> excel-native datetimes; everything else passes through so
    numbers stay numeric (sortable/summable) and None becomes an empty cell.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    return value


def _autosize(ws, headers, rows, min_width=10, max_width=40):
    """Widen each column to fit its widest cell (clamped)."""
    for col_idx in range(len(headers)):
        longest = len(str(headers[col_idx]))
        for row in rows:
            if col_idx < len(row) and row[col_idx] is not None:
                longest = max(longest, len(str(row[col_idx])))
        width = max(min_width, min(max_width, longest + 2))
        ws.column_dimensions[get_column_letter(col_idx + 1)].width = width


def export_readings(rows, headers, path, title="DewK data export", generated_at=None):
    """Write the given rows/headers to an .xlsx at `path`.

    rows    : list of row-lists (values as shown in the table).
    headers : column titles.
    title   : sheet title shown in the header block.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "Readings"

    ws["A1"] = title
    ws["A1"].font = _TITLE_FONT
    ws["A2"] = f"{dewkMeta.APP_NAME} {dewkMeta.__version__}"
    ws["A3"] = f"Generated: {_now_text(generated_at)}"
    ws["A4"] = f"Rows: {len(rows)}"

    header_row = 6
    for col_idx, name in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=col_idx, value=str(name))
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.border = _BORDER
        cell.alignment = Alignment(horizontal="center")

    for r, row in enumerate(rows, start=header_row + 1):
        for c, value in enumerate(row, start=1):
            cell = ws.cell(row=r, column=c, value=_cell_value(value))
            cell.border = _BORDER

    _autosize(ws, headers, rows)
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)
    wb.save(path)
    return path


# Columns for the hand-filled blank log form.
_BLANK_FORM_COLUMNS = (
    "Date", "Time", "Instrument", "Sensor ID", "Serial",
    "Temperature", "Humidity %", "Technician", "Notes",
)


def export_blank_form(path, rows=30, generated_at=None):
    """Write an empty, printable log sheet with `rows` blank ruled lines."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Log form"

    ws["A1"] = f"{dewkMeta.APP_NAME} — Manual reading log"
    ws["A1"].font = _TITLE_FONT

    # Fill-in header block for context the DB would normally carry.
    info = [
        ("Instrument model / serial:", ""),
        ("Location / area:", ""),
        ("Prepared:", _now_text(generated_at)),
    ]
    for i, (label, value) in enumerate(info, start=2):
        ws.cell(row=i, column=1, value=label).font = _HEADER_FONT
        ws.cell(row=i, column=2, value=value)

    header_row = 6
    for col_idx, name in enumerate(_BLANK_FORM_COLUMNS, start=1):
        cell = ws.cell(row=header_row, column=col_idx, value=name)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.border = _BORDER
        cell.alignment = Alignment(horizontal="center")

    for r in range(header_row + 1, header_row + 1 + rows):
        for c in range(1, len(_BLANK_FORM_COLUMNS) + 1):
            ws.cell(row=r, column=c).border = _BORDER

    _autosize(ws, _BLANK_FORM_COLUMNS, [], min_width=12)
    wb.save(path)
    return path

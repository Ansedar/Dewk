"""Build an out-of-tolerance (OOT) deviation-chart report.

Two renderers over one layout:
  * build_report_html()  -> HTML for the on-screen preview and for Qt printing
                            / PDF export (QTextDocument).
  * write_report_xlsx()  -> a real .xlsx via xlsxwriter, matching a typical
                            deviation-chart layout (this replaces the CSV-based
                            dewkXLSXFormatter.ExcelFromCSV).

Both consume the OOT rows produced by dewkAnalysis.oot_readings() plus a
ReportMeta describing the page header. Kept free of Qt so it stays testable and
the xlsx path carries no GUI dependency.

The shop id and the limits citation are not baked in. Defaults are the
placeholders ``<SHOP_ID>`` and ``<LIMITS_REFERENCE>``. A deployment overrides
them with ``shopId`` and ``limitsReference`` in config.ini (see
``load_report_identity``); the GUI also edits those keys from Settings → Comms.
"""
import configparser
from dataclasses import dataclass
from html import escape
from typing import Optional

import xlsxwriter

# Neutral stand-ins. Real deployments set shopId / limitsReference in config.ini.
DEFAULT_SHOP_ID = "<SHOP_ID>"
DEFAULT_LIMITS_REFERENCE = "<LIMITS_REFERENCE>"

# Report column order (Temperature and Humidity each split into value + unit in
# the xlsx, but read as one logical column here and in the HTML preview).
COLUMNS = ("Serial", "Date", "Time", "Temperature", "Humidity", "Reason")


@dataclass
class ReportMeta:
    """Everything the page header needs; the data rows come in separately."""
    area: str = ""
    unit: str = "F"                       # temperature unit shown ("F" or "C")
    temp_center: Optional[float] = None   # None when no temperature tolerance
    temp_tol: Optional[float] = None
    hum_center: Optional[float] = None    # None when no humidity tolerance
    hum_tol: Optional[float] = None
    shop_id: str = DEFAULT_SHOP_ID
    limits_ref: str = DEFAULT_LIMITS_REFERENCE
    serial_label: str = "Serial"  # header for the first column (report-by field)

    @property
    def temp_unit_label(self):
        return "F°" if self.unit == "F" else "C°"

    def limits_line(self):
        """e.g. 'TEMP:72.5±12.5F°  HUM:40±20%' (omits a side with no tolerance)."""
        parts = []
        if self.temp_center is not None and self.temp_tol is not None:
            parts.append(f"TEMP:{self.temp_center:g}±{self.temp_tol:g}{self.unit}°")
        if self.hum_center is not None and self.hum_tol is not None:
            parts.append(f"HUM:{self.hum_center:g}±{self.hum_tol:g}%")
        return "  ".join(parts)


def limits_from_minmax(low, high):
    """(low, high) tolerance -> (center, half-span) for the header line."""
    return (low + high) / 2, (high - low) / 2


def load_report_identity(config_path="config.ini"):
    """Return ``(shop_id, limits_ref)`` from config.ini, or the placeholders.

    Blank or missing keys keep ``DEFAULT_SHOP_ID`` / ``DEFAULT_LIMITS_REFERENCE``
    so a fresh checkout still prints a complete header.
    """
    shop_id = DEFAULT_SHOP_ID
    limits_ref = DEFAULT_LIMITS_REFERENCE
    parser = configparser.ConfigParser()
    parser.optionxform = str  # preserve camelCase keys (shopId, limitsReference)
    try:
        parser.read(config_path)
        shop = parser.get("default", "shopId", fallback="").strip()
        ref = parser.get("default", "limitsReference", fallback="").strip()
    except configparser.Error:
        return shop_id, limits_ref
    return (shop or shop_id), (ref or limits_ref)


def _xlsx_header_field(value):
    """Escape '&' so a shop id or citation is not read as a header code."""
    return str(value).replace("&", "&&")


# ---- shared cell text --------------------------------------------------------
def _temp_text(meta, value):
    return "" if value is None else f"{value:.2f} {meta.temp_unit_label}"


def _hum_text(value):
    return "" if value is None else f"{value:.1f} %"


def _oot_label(reasons):
    """Compact T / H / H&T label for a row's OOT reason codes."""
    has_temp = any(r in ("HIGH_TEMP", "LOW_TEMP") for r in reasons)
    has_hum = any(r in ("HIGH_HUM", "LOW_HUM") for r in reasons)
    if has_temp and has_hum:
        return "H&T"
    if has_temp:
        return "T"
    if has_hum:
        return "H"
    return ""


def _row_reason(row):
    """The Reason cell for one OOT row.

    A real-world cause attributed by dewkCauses is what the form is actually
    asking for, so it wins when present; the compact T/H/H&T label is the
    fallback for the mechanical HIGH_TEMP / LOW_HUM codes.
    """
    cause = row.get("cause")
    if cause:
        return str(cause)
    return _oot_label(row["reasons"])


# ---- HTML (preview + Qt print / PDF) ----------------------------------------
def build_report_html(meta, rows, blank_rows=0):
    """Return the report as an HTML document.

    rows       : dicts from dewkAnalysis.oot_readings().
    blank_rows : append this many empty rows (for a fill-in-by-hand template).
    """
    head_left = f"SHOP:{escape(meta.shop_id)}<br>AREA:{escape(meta.area)}"
    head_center = "THERMOHYGROMETER<br>GRAPH DEVIATION CHART OOT"
    head_right = f"{escape(meta.limits_ref)}<br>{escape(meta.limits_line())}"

    parts = [
        "<html><head><meta charset='utf-8'></head><body>",
        "<table width='100%' cellspacing='0' cellpadding='2' "
        "style='margin-bottom:10px;'>",
        "<tr>",
        f"<td align='left' valign='top'>{head_left}</td>",
        f"<td align='center' valign='top'><b>{head_center}</b></td>",
        f"<td align='right' valign='top'>{head_right}</td>",
        "</tr></table>",
        "<table border='1' cellspacing='0' cellpadding='3' width='100%'>",
        "<tr>" + "".join(f"<th>{escape(c)}</th>" for c in ((meta.serial_label,) + COLUMNS[1:])) + "</tr>",
    ]
    for r in rows:
        cells = [
            escape(str(r["serial"])),
            escape(str(r["date"])),
            escape(str(r["time"])),
            escape(_temp_text(meta, r["temperature"])),
            escape(_hum_text(r["humidity"])),
            escape(_row_reason(r)),
        ]
        parts.append("<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
    for _ in range(blank_rows):
        parts.append("<tr>" + "<td>&nbsp;</td>" * len(COLUMNS) + "</tr>")
    parts.append("</table></body></html>")
    return "".join(parts)


# ---- xlsx (Save as Excel) ---------------------------------------------------
def write_report_xlsx(path, meta, rows, blank_rows=0):
    """Write the report to an .xlsx at `path` in the deviation-chart layout."""
    wb = xlsxwriter.Workbook(path)
    ws = wb.add_worksheet("OOT")
    try:
        _write_xlsx(wb, ws, meta, rows, blank_rows)
    finally:
        wb.close()


def _write_measure(ws, row, col, value, unit, val_fmt, unit_fmt):
    """Write a measurement across two cells: numeric value then its unit."""
    if value is None:
        ws.write_blank(row, col, None, val_fmt)
    else:
        ws.write_number(row, col, float(value), val_fmt)
    ws.write(row, col + 1, unit, unit_fmt)


def _write_xlsx(wb, ws, meta, rows, blank_rows):
    center = wb.add_format({'border': 1, 'align': 'center', 'valign': 'vcenter'})
    val_left = wb.add_format({'top': True, 'bottom': True, 'left': True,
                              'align': 'right', 'num_format': '0.00'})
    unit_right = wb.add_format({'top': True, 'bottom': True, 'right': True,
                                'align': 'left'})
    bold = wb.add_format({'bold': True, 'border': 1, 'align': 'center',
                          'valign': 'vcenter'})

    ws.set_paper(0)
    ws.set_column('A:A', 12)
    ws.set_column('B:B', 11)
    ws.set_column('C:C', 9)
    ws.set_column('D:D', 8)
    ws.set_column('E:E', 4)
    ws.set_column('F:F', 8)
    ws.set_column('G:G', 4)
    ws.set_column('H:H', 22)
    ws.repeat_rows(0)  # repeat the header row on every printed page
    ws.set_header(
        f"&LSHOP:{_xlsx_header_field(meta.shop_id)}\nAREA:{_xlsx_header_field(meta.area)}"
        f"&CTHERMOHYGROMETER\nGRAPH DEVIATION CHART OOT"
        f"&R{_xlsx_header_field(meta.limits_ref)}\n{_xlsx_header_field(meta.limits_line())}"
    )

    ws.write('A1', meta.serial_label, bold)
    ws.write('B1', "Date", bold)
    ws.write('C1', "Time", bold)
    ws.merge_range('D1:E1', "Temperature", bold)
    ws.merge_range('F1:G1', "Humidity", bold)
    ws.write('H1', "Reason", bold)

    r = 1
    for row in rows:
        ws.write(r, 0, row["serial"], center)
        ws.write(r, 1, row["date"], center)
        ws.write(r, 2, row["time"], center)
        _write_measure(ws, r, 3, row["temperature"], meta.temp_unit_label,
                       val_left, unit_right)
        _write_measure(ws, r, 5, row["humidity"], "%", val_left, unit_right)
        ws.write(r, 7, _row_reason(row), unit_right)
        r += 1

    # A::H format per column, reused for blank template rows.
    blank_fmts = [center, center, center, val_left, unit_right,
                  val_left, unit_right, unit_right]
    for _ in range(blank_rows):
        for col, fmt in enumerate(blank_fmts):
            ws.write_blank(r, col, None, fmt)
        r += 1

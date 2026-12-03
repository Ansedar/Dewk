"""Tests for the OOT deviation-chart report layer.

Covers the pure pieces (no Qt needed):
  * dewkAnalysis.oot_readings  -- which readings are flagged, their reasons,
                                  and °F conversion.
  * dewkReport.build_report_html / write_report_xlsx  -- the two renderers.

Run directly:   python tests/test_report.py
Or with pytest: pytest tests/test_report.py
"""
import os
import sys
import tempfile
import zipfile
from html import escape

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dewkAnalysis import (oot_readings, REASON_HIGH_TEMP, REASON_LOW_TEMP,
                          REASON_HIGH_HUM, REASON_LOW_HUM)
from dewkReport import (ReportMeta, build_report_html, write_report_xlsx,
                        limits_from_minmax, load_report_identity,
                        DEFAULT_SHOP_ID, DEFAULT_LIMITS_REFERENCE)

# Reading rows in DewkDB.READING_COLUMNS order:
#   reading_ts, instrument, channel, nickname, serial, temperature(°C), humidity, interval
SAMPLE_ROWS = [
    ['2024-01-01 08:00:00', '1620A', '1', 'Lab A', 'S1', 30.0, 45.0, 600],  # 86°F -> HIGH_TEMP
    ['2024-01-01 08:10:00', '1620A', '1', 'Lab A', 'S1', 20.0, 10.0, 600],  # 68°F ok, hum 10 -> LOW_HUM
    ['2024-01-01 08:20:00', '1620A', '1', 'Lab A', 'S1', 22.0, 45.0, 600],  # 71.6°F ok, hum ok
    ['2024-01-01 08:05:00', '1620A', '1', 'Lab A', 'S0', 10.0, 70.0, 600],  # 50°F LOW_TEMP + hum 70 HIGH_HUM
]


def test_oot_readings_flags_and_reasons():
    # Tolerances given in °F for temperature, % for humidity.
    oot = oot_readings(SAMPLE_ROWS, temp_limits=(60, 85), hum_limits=(20, 60),
                       temp_unit="F")

    # Three readings are OOT; the fully in-tolerance one is dropped.
    assert len(oot) == 3

    # Sorted by (serial, timestamp): S0 before S1.
    s0 = oot[0]
    assert s0["serial"] == "S0"
    assert set(s0["reasons"]) == {REASON_LOW_TEMP, REASON_HIGH_HUM}
    assert abs(s0["temperature"] - 50.0) < 1e-9  # 10°C -> 50°F
    assert s0["date"] == "2024-01-01" and s0["time"] == "08:05:00"

    high_temp = next(o for o in oot if o["serial"] == "S1" and o["time"] == "08:00:00")
    assert high_temp["reasons"] == [REASON_HIGH_TEMP]
    assert abs(high_temp["temperature"] - 86.0) < 1e-9  # 30°C -> 86°F

    low_hum = next(o for o in oot if o["serial"] == "S1" and o["time"] == "08:10:00")
    assert low_hum["reasons"] == [REASON_LOW_HUM]


def test_oot_readings_celsius_and_single_limit():
    # Only humidity limits -> temperature never flagged.
    oot = oot_readings(SAMPLE_ROWS, temp_limits=None, hum_limits=(20, 60),
                       temp_unit="C")
    reasons = {r for o in oot for r in o["reasons"]}
    assert REASON_HIGH_TEMP not in reasons and REASON_LOW_TEMP not in reasons
    assert reasons <= {REASON_HIGH_HUM, REASON_LOW_HUM}
    # In °C, no conversion: the 30°C reading is reported as 30.0.
    hot = oot_readings(SAMPLE_ROWS, temp_limits=(15, 25), hum_limits=None,
                       temp_unit="C")
    assert any(abs(o["temperature"] - 30.0) < 1e-9 for o in hot)


def test_build_report_html_has_header_and_rows():
    tc, tt = limits_from_minmax(60, 85)
    hc, ht = limits_from_minmax(20, 60)
    meta = ReportMeta(area="Bldg 5", unit="F",
                      temp_center=tc, temp_tol=tt, hum_center=hc, hum_tol=ht)
    oot = oot_readings(SAMPLE_ROWS, temp_limits=(60, 85), hum_limits=(20, 60),
                       temp_unit="F")
    html = build_report_html(meta, oot)

    # The retired workplace id and citation are split so a history rewrite that
    # replaces those exact strings does not rewrite these assertions into the
    # placeholders the report now prints.
    retired_shop = "SHOP:" + "670"
    retired_citation = "NA17-" + "35FR-06"
    assert f"SHOP:{escape(DEFAULT_SHOP_ID)}" in html
    assert retired_shop not in html
    assert retired_citation not in html
    assert escape(DEFAULT_LIMITS_REFERENCE) in html
    assert "AREA:Bldg 5" in html
    assert "GRAPH DEVIATION CHART OOT" in html
    assert "TEMP:72.5" in html and "HUM:40" in html
    # The chart prints a compact T / H / H&T label, not the HIGH_TEMP code.
    assert "<td>T</td>" in html
    assert "<td>H</td>" in html
    assert "<td>H&amp;T</td>" in html


def test_load_report_identity_uses_config_or_placeholders():
    path = tempfile.mktemp(suffix=".ini")
    try:
        assert load_report_identity(path) == (DEFAULT_SHOP_ID, DEFAULT_LIMITS_REFERENCE)
        with open(path, "w", encoding="utf-8") as f:
            f.write("[default]\nshopId = LAB-A\nlimitsReference = LOCAL-SPEC-1\n")
        assert load_report_identity(path) == ("LAB-A", "LOCAL-SPEC-1")
        with open(path, "w", encoding="utf-8") as f:
            f.write("[default]\nshopId = \nlimitsReference = \n")
        assert load_report_identity(path) == (DEFAULT_SHOP_ID, DEFAULT_LIMITS_REFERENCE)
    finally:
        if os.path.exists(path):
            os.remove(path)


def test_write_report_xlsx_produces_valid_workbook():
    tc, tt = limits_from_minmax(60, 85)
    meta = ReportMeta(area="Bldg 5", unit="F", temp_center=tc, temp_tol=tt)
    oot = oot_readings(SAMPLE_ROWS, temp_limits=(60, 85), hum_limits=(20, 60),
                       temp_unit="F")
    path = tempfile.mktemp(suffix=".xlsx")
    try:
        write_report_xlsx(path, meta, oot, blank_rows=5)
        assert os.path.exists(path) and os.path.getsize(path) > 0
        # A valid .xlsx is a zip archive containing the worksheet part.
        assert zipfile.is_zipfile(path)
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            assert any(n.startswith("xl/worksheets/") for n in names)
            blob = b"".join(z.read(n) for n in names)
            assert b"SHOP:" + b"670" not in blob
            assert b"NA17-" + b"35FR-06" not in blob
            # xlsxwriter stores the header as XML, so < and > are escaped.
            assert b"SHOP:&lt;SHOP_ID&gt;" in blob
            assert b"&lt;LIMITS_REFERENCE&gt;" in blob
    finally:
        if os.path.exists(path):
            os.remove(path)


if __name__ == "__main__":
    test_oot_readings_flags_and_reasons()
    print("oot_readings flags + reasons: OK")
    test_oot_readings_celsius_and_single_limit()
    print("oot_readings celsius + single limit: OK")
    test_build_report_html_has_header_and_rows()
    print("build_report_html: OK")
    test_load_report_identity_uses_config_or_placeholders()
    print("load_report_identity: OK")
    test_write_report_xlsx_produces_valid_workbook()
    print("write_report_xlsx: OK")
    print("All report tests passed.")

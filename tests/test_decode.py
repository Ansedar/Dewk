"""Decode tests using the authoritative sample from
"1620 Binary Data Interpretation.pdf".

Run directly:   python tests/test_decode.py
Or with pytest: pytest tests/test_decode.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dewkInterpreter import Interpreter

# The exact byte stream from the PDF's "Sample file" section.
SAMPLE_HEX = (
    "80 02 8D 31 36 32 30 00 30 00 30 2E 36 34 00 89"
    "32 36 32 36 2D 53 00 30 00 53 45 4E 53 4F 52 20"
    "31 00 8A 30 00 30 00 30 00 81 03 88 08 12 87 03"
    "07 07 07 37 00 86 01 96 00 5E 01 0A 00 07 C8 00"
    "BC 02 2C 01 00 96 00 5E 01 0A 00 00 C8 00 BC 02"
    "2C 01 8F 82 18 29 00 83 24 05 00 11 FC 13 FE 1B"
    "FB 26 FD 2C F9 38 FB 8E B9 E6"
)
SAMPLE_BYTES = bytes.fromhex(SAMPLE_HEX.replace(" ", ""))

# Expected series from the PDF's "Data interpretation" section.
EXPECTED_CH1T = [24.41, 24.58, 24.60, 24.68, 24.79, 24.85, 24.97]
EXPECTED_CH1H = [36.5, 36.1, 36.3, 36.0, 36.2, 35.8, 36.0]


def _write_sample():
    fd, path = tempfile.mkstemp(suffix=".loo")
    with os.fdopen(fd, "wb") as f:
        f.write(SAMPLE_BYTES)
    return path


def _approx_equal(a, b, tol=1e-9):
    return len(a) == len(b) and all(abs(x - y) < tol for x, y in zip(a, b))


def test_checksum_valid():
    path = _write_sample()
    try:
        with Interpreter(path) as interp:
            assert interp.is_data_intact(path), "checksum from PDF sample should validate"
    finally:
        os.remove(path)


def test_decode_series():
    path = _write_sample()
    try:
        with Interpreter(path) as interp:
            interp.start()
            data = interp.get_data()
    finally:
        os.remove(path)

    assert len(data) == 1, f"expected one block, got {len(data)}"
    block = next(iter(data.values()))

    assert _approx_equal(block["ch1t"], EXPECTED_CH1T), \
        f"ch1t mismatch:\n  got:      {block['ch1t']}\n  expected: {EXPECTED_CH1T}"
    assert _approx_equal(block["ch1h"], EXPECTED_CH1H), \
        f"ch1h mismatch:\n  got:      {block['ch1h']}\n  expected: {EXPECTED_CH1H}"

    # Header metadata sanity checks from the PDF.
    assert block["IMod"] == "1620"
    assert block["interval"] == 300  # interval code 0x08 -> 300 s


if __name__ == "__main__":
    test_checksum_valid()
    print("checksum: OK")
    test_decode_series()
    print("decode series: OK")
    print("All decode tests passed.")

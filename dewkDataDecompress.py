import os

from PyQt6.QtCore import QDateTime, QDate, QTime

from dewkConstants import TIME_INTERVAL_LIST, MarkerBytes

# ----------------------------------------------------------------------------
# Overview of the .loo binary log format (1620/5020A/1620A, version 2)
#
#   A file is one or more BLOCKS.  Each block = a HEADER followed by measurement
#   data, and the file ends with a checksum.
#
#     header   : starts with 0x80, ends with 0x8F. Carries instrument/sensor IDs,
#                start date/time, recording interval, resolution, alarm settings
#                and which channel/parameters are being recorded.
#     data     : two's-complement OFFSETS from a per-channel BASE value. One byte
#                per measurement. When an offset would leave its valid range a new
#                base (0x82-0x85) is written to re-centre it.
#     checksum : 0x8E followed by two bytes (low, high).
#
# This module (DecompressToDB) holds the low-level file reading: header parsing,
# base values, string/date fields and checksum verification. The actual byte
# stream walk lives in dewkInterpreter.Interpreter (a subclass).
# ----------------------------------------------------------------------------


class DecompressToDB:
    def __init__(self, file_path):
        self.is_job_done = False
        self.final_data = dict()  # {header_datetime_key: data_block}

        # NOTE: the file is opened once here; every read continues from the
        # current position rather than the start of the file.
        self.openFile = open(file_path, "rb")

        self.start_datetime = False
        self.collected_data = [[], []]
        self.ir = [0] * 2
        self.file_path = file_path

    def __del__(self):
        if hasattr(self, 'openFile') and self.openFile:
            self.openFile.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if hasattr(self, 'openFile') and self.openFile:
            self.openFile.close()
        return False

    #   Main function where the show happens (implemented in Interpreter).
    def interpret(self):
        pass

    def write_to_db(self):
        pass

    def get_data(self):
        if self.is_job_done:
            return self.final_data
        raise ValueError("dewkDataDecompress not done yet in Interpreter")

########################################################################################################################
    # get_header_info runs each time a new header (0x80) is found in the file.
    def get_header_info(self):
        # header_info holds everything decoded from one header block.
        header_info = dict(
            recopt=b'',  # One byte: which channel/parameters are recorded.
            alarms=b'',  # 28 bytes: alarm settings (upper/lower/rate limits).
            dattim=QDateTime(),  # Date/time of the first measurement set.
            interv=0,  # Seconds between measurements (0 is not valid).
            tmp_res=-1,  # Decimal places for temperature (default 2).
            hum_res=-1,  # Decimal places for humidity (default 1).
            senone=[''] * 3,  # Sensor 1: Model, Serial, Nickname (ID).
            sentwo=[''] * 3,  # Sensor 2: Model, Serial, Nickname (ID).
            instru=[''] * 3  # Instrument: Model, Serial, Firmware Version.
        )
        while True:
            read_byte = self.openFile.read(1)
            match read_byte:
                case MarkerBytes.INSTRUMENT_ID:
                    header_info['instru'] = self._open_file_and_read_three_strings()
                    continue
                case MarkerBytes.SENSOR_1_ID:
                    header_info['senone'] = self._open_file_and_read_three_strings()
                    continue
                case MarkerBytes.SENSOR_2_ID:
                    header_info['sentwo'] = self._open_file_and_read_three_strings()
                    continue
                case MarkerBytes.RECORDING_OPTION:
                    header_info['recopt'] = self.openFile.read(1)
                    continue
                case MarkerBytes.INTERVAL_RESOLUTION:
                    # First byte: interval code (index into TIME_INTERVAL_LIST).
                    interval_byte = int.from_bytes(self.openFile.read(1), byteorder='big')
                    if interval_byte < len(TIME_INTERVAL_LIST):
                        header_info['interv'] = TIME_INTERVAL_LIST[interval_byte]
                    else:
                        raise ValueError("Invalid interval")
                    # Second byte: resolution. The low hex digit is the number of
                    # decimal places for temperature, the high hex digit for humidity.
                    # e.g. 0x12 -> temperature 2 dp (0.01 C), humidity 1 dp (0.1 %).
                    hum_and_tmp_res = self.openFile.read(1)
                    header_info['tmp_res'] = int(hum_and_tmp_res.hex()[1], 16)
                    header_info['hum_res'] = int(hum_and_tmp_res.hex()[0], 16)
                    del interval_byte, hum_and_tmp_res
                    continue
                case MarkerBytes.DATE_TIME:
                    dt = self._open_file_and_read_date_time()
                    header_info['dattim'] = QDateTime(
                        QDate(dt['year'], dt['month'], dt['day']),
                        QTime(dt['hour'], dt['minute'], dt['second'])
                    )
                    del dt
                    continue
                case MarkerBytes.ALARM_SETTINGS:
                    # TODO handle and calculate alarm settings (28 bytes).
                    header_info['alarms'] = self.openFile.read(28)
                    continue
                case MarkerBytes.EOF:
                    raise EOFError("Unexpected end of file while reading header")
                case MarkerBytes.END_HEADER:
                    return header_info

    #   Used to get started with the first header only.
    #   The byte right after START_HEADER (0x80) is the log format version.
    def _read_header_version_ok(self):
        version_byte = self.openFile.read(1)
        if version_byte == MarkerBytes.EOF:
            raise EOFError("Unexpected end of file while reading header version")
        if version_byte == b'\x02':
            return True
        raise ValueError("Unsupported log format version")

    #   Reads a two-byte base value and returns it as a float.
    def get_base(self, resolution):
        """Read a two-byte base value from the file and return it as a float.

        Per the 1620 binary format the base is a reference point that following
        offsets are measured from:
            - byte 1 is the INTEGER part in whole degrees Celsius / whole percent
              (two's complement, so negative temperatures are supported);
            - byte 2 is the FRACTIONAL part, an integer count of resolution-units,
              scaled by 10**-resolution.

        Examples:
            temperature (resolution=2):  18 29 -> 24 + 41 * 0.01 = 24.41
            humidity    (resolution=1):  24 05 -> 36 +  5 * 0.1  = 36.5
        """
        integer_part = int.from_bytes(self.openFile.read(1), byteorder='big', signed=True)
        fractional_part = int.from_bytes(self.openFile.read(1), byteorder='big', signed=False)
        return integer_part + fractional_part * (10 ** -resolution)

    #   Reads three NUL-terminated strings (Model, Serial, ID/Version).
    def _open_file_and_read_three_strings(self):
        _string_number = 0
        ts = [b''] * 3
        while True:
            b = self.openFile.read(1)
            match b:
                case b'\x00':
                    if _string_number > 1:
                        break
                    _string_number += 1
                case _:
                    ts[_string_number] += b
        return [undecoded_bytes.decode() for undecoded_bytes in ts]

    #   Reads six date/time bytes and returns them as a dict.
    def _open_file_and_read_date_time(self):
        d_t = self.openFile.read(6)
        # Year is an offset from 2000; the rest are literal month/day/hour/min/sec.
        ymdhms = {'year': 2000, 'month': 0, 'day': 0, 'hour': 0, 'minute': 0, 'second': 0}
        for n, t in enumerate(ymdhms):
            ymdhms[t] += d_t[n]
        return ymdhms

    # Verifies file integrity using the trailing checksum, before interpreting.
    def is_data_intact(self, filename):
        """Return True if the file's trailing checksum validates.

        The file ends with: 0x8E <low byte> <high byte>. The 16-bit checksum
        value is (low | high << 8). Summing every byte up to and including the
        0x8E marker, then adding the checksum value, must be 0 modulo 2**16.
        """
        with open(filename, "rb") as infile:
            data = infile.read()

        # Need at least the marker + two checksum bytes.
        if len(data) < 3 or data[-3] != MarkerBytes.CHECKSUM[0]:
            return False

        checksum_value = data[-2] | (data[-1] << 8)
        body_through_marker = data[:-2]  # everything up to and including 0x8E
        total = (sum(body_through_marker) + checksum_value) & 0xFFFF

        return total == 0

    def delete_dumpfile(self):  # TODO: investigate implementation
        if not self.is_job_done:
            raise ValueError("Can't delete file: dewkDataDecompress not done yet in Interpreter")
        if os.path.exists(self.file_path):
            os.remove(self.file_path)
            return f"{self.file_path} has been deleted."
        return f"{self.file_path} does not exist."


if __name__ == '__main__':
    import sys
    if len(sys.argv) != 2:
        print("usage: python dewkDataDecompress.py <dump.loo>", file=sys.stderr)
        raise SystemExit(2)
    dewk = DecompressToDB(sys.argv[1])

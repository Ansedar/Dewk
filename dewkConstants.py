from enum import Enum


CHECKSUM_ZERO = "0000"
TIME_INTERVAL_LIST = (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1200, 1800, 3600)


class MarkerBytes(bytes, Enum):
    EOF = b""
    START_HEADER = b"\x80"
    RECORDING_OPTION = b"\x81"
    CH1_BASE_TEMP = b"\x82"
    CH1_BASE_HUM = b"\x83"
    CH2_BASE_TEMP = b"\x84"
    CH2_BASE_HUM = b"\x85"
    ALARM_SETTINGS = b"\x86"
    DATE_TIME = b"\x87"
    INTERVAL_RESOLUTION = b"\x88"
    SENSOR_1_ID = b"\x89"
    SENSOR_2_ID = b"\x8A"
    RESERVED_1 = b"\x8B"
    RESERVED_2 = b"\x8C"
    INSTRUMENT_ID = b"\x8D"
    CHECKSUM = b"\x8E"
    END_HEADER = b"\x8F"


class RecordingOption(bytes, Enum):
    T1 = b"\x01"
    H1 = b"\x02"
    TH1 = b"\x03"
    T2 = b"\x04"
    T1T2 = b"\x05"
    H1T2 = b"\x06"
    TH1T2 = b"\x07"
    H2 = b"\x08"
    T1H2 = b"\x09"
    H1H2 = b"\x0A"
    TH1H2 = b"\x0B"
    TH2 = b"\x0C"
    T1TH2 = b"\x0D"
    H1TH2 = b"\x0E"
    TH1TH2 = b"\x0F"

from PyQt6.QtCore import QDateTime
from dewkdb import DewkDB

#open file
#get first header
## LOOP ##
# interpret header
# end header
# check for base change and new header and alternate data reading
# if base changes, change base, continue
# if new header, change header, goto LOOP
# interpret data
# store data in db
# close and delete file

class DecompressToDB:
    def __init__(self, file_path):
        # CONSTANTS
        self.CHECKSUM_ZERO = '0000'
        # MARKER BYTES
        self.EOF = b''
        self.START_HEADER = b'\x80'
        self.RECORDING_OPTION = b'\x81'
        self.CH1_BASE_TEMP = b'\x82'
        self.CH1_BASE_HUM = b'\x83'
        self.CH2_BASE_TEMP = b'\x84'
        self.CH2_BASE_HUM = b'\x85'
        self.ALARM_SETTINGS = b'\x86'
        self.DATE_TIME = b'\x87'
        self.INTERVAL_RESOLUTION = b'\x88'
        self.SENSOR_1_ID = b'\x89'
        self.SENSOR_2_ID = b'\x8A'
        self.RESERVED_1 = b'\x8B'
        self.RESERVED_2 = b'\x8C'
        self.INSTRUMENT_ID = b'\x8D'
        self.CHECKSUM = b'\x8E'
        self.END_HEADER = b'\x8F'

        # RECORDING INTERVALS

        self.B_ONE_SEC = b'\x00'
        self.B_TWO_SEC = b'\x01'
        self.B_FIVE_SEC = b'\x02'
        self.B_TEN_SEC = b'\x03'
        self.B_FIFTEEN_SEC = b'\x04'
        self.B_THRTY_SEC = b'\x05'
        self.B_ONE_MIN = b'\x06'
        self.B_TWO_MIN = b'\x07'
        self.B_FIVE_MIN = b'\x08'
        self.B_TEN_MIN = b'\x09'
        self.B_FIFTEEN_MIN = b'\x0A'
        self.B_TWENTY_MIN = b'\x0B'
        self.B_THRTY_MIN = b'\x0C'
        self.B_ONE_HOUR = b'\x0D'
        self.TIME_INTERVAL_LIST = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1200, 1800, 3600]
        #    data           | Binary interpretation ( 1 is on, 0 is off ), case \x00 will never be used as it would mean no measurement is taken
        # RECORDING OPTIONS | sensor 1 temp | sensor 1 hum | sensor 2 temp | sensor 2 hum |
        self.T1     = b'\x01'#      █1               0               0              0
        self.H1     = b'\x02'#       0              █1               0              0
        self.TH1    = b'\x03'#      █1              █1               0              0       1st most likely TBU
        self.T2     = b'\x04'#       0               0              █1              0
        self.T1T2   = b'\x05'#      █1               0              █1              0
        self.H1T2   = b'\x06'#       0              █1              █1              0
        self.TH1T2  = b'\x07'#      █1              █1              █1              0
        self.H2     = b'\x08'#       0               0               0             █1
        self.T1H2   = b'\x09'#      █1               0               0             █1
        self.H1H2   = b'\x0a'#       0              █1               0             █1
        self.TH1H2  = b'\x0b'#      █1              █1               0             █1
        self.TH2    = b'\x0c'#       0               0              █1             █1       2nd most likely TBU
        self.T1TH2  = b'\x0d'#      █1               0              █1             █1
        self.H1TH2  = b'\x0e'#       0              █1              █1             █1
        self.TH1TH2 = b'\x0f'#      █1              █1              █1             █1       3rd most likely TBU

        # INITIAL VARIABLES
        # Keep in mind: the file is opened when an instance of Interpreter is created.
        # this means that each following read from a file will not start from the beginning of the file but from the current position.
        self.openFile = open(data, "br")

        self.start_datetime = False
        self.collected_data = [[], []]
        # self.intd_data_dics_block_list = []
        self.ir = [0] * 2
        self.file_path = file_path

# End init

    def __del__(self):
        self.openFile.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if hasattr(self, 'openFile') and self.openFile:
            self.openFile.close()
        return False
    
    def get_header_info(self):
        # Init of header_info dictionary contains all the information from the header
        header_info = dict( 
                            header=b'', # One byte specifying log format version.
                            recopt=b'', # One byte specifying recording options.
                            alarms=b'', # 28 bytes specifying alarm settings, upper and lower limits for tolerances. (Not a priority)
                            dattim=QDateTime(), # 6 bytes specifying date and time of the first measurement. !mportant
                            interv=0, # One byte specifying the interval between measurements.
                            resolu=0, # One byte specifying the resolution of the data.
                            senone=[''] * 3, # Three strings specifying the sensor 1 Model, Serial, Nickname (ID).
                            sentwo=[''] * 3, # Three strings specifying the sensor 2 Model, Serial, Nickname (ID).
                            instru=[''] * 3  # Three strings specifying the instrument Model, Serial, Firmware Version.
                           )
        while True:
            read_byte = self.openFile.read(1)
            match read_byte:
                case self.INSTRUMENT_ID:
                    # get instrument id
                    header_info['instru'] = self.openFile_and_read_three_strings()
                    continue
                case self.SENSOR_1_ID:
                    # get sensor 1 id
                    header_info['senone'] = self.openFile_and_read_three_strings()
                    continue
                case self.SENSOR_2_ID:
                    # get sensor 2 id
                    header_info['sentwo'] = self.openFile_and_read_three_strings()
                    continue
                case self.RECORDING_OPTION:
                    # get recording option
                    header_info['recopt'] = self.openFile.read(1)
                    continue
                case self.INTERVAL_RESOLUTION:
                    # get interval and resolution
                    header_info['interv'] = int.from_bytes(self.openFile.read(1), 'big')
                    header_info['resolu'] = int.from_bytes(self.openFile.read(1), 'big')
                    continue
                case self.DATE_TIME:
                    # get date time
                    dt = self.openFile_and_read_date_time()
                    header_info['dattim'] = QDateTime(dt['year'],dt['month'],dt['day'],dt['hour'],dt['minute'],dt['second'])
                    continue
                case self.ALARM_SETTINGS:
                    # get alarm settings
                    header_info['alarms'] = self.openFile.read(28)
                    continue
                case self.EOF:
                    raise EOFError("Unexpected end of file while reading header")
                case self.END_HEADER:
                    return header_info
#   Used to get started with the first header only.
    def read_header_start(self):
        while True:
            this_byte = self.openFile.read(1)
            if this_byte == self.START_HEADER:
                version = self.openFile.read(1)
                if version != b'\x02':
                    raise ValueError("Unsupported log format version")
                return True
            elif this_byte == self.EOF:
                raise EOFError("Unexpected end of file while reading header")
                return False
            else:
                continue
#   Main function where the show happens
    def start(self):
        temp = []
        hum = []
        rec_len = 0
        header_info = None
        
        # the initial header read
        if self.read_header_start():
            header_info = self.get_header_info()
        else:
            raise ValueError("No valid header found")
        
        while True:
            read_byte = self.openFile.read(1)
            match read_byte:
                case self.START_HEADER:
                    header_info = self.get_header_info()
                    continue
                case self.CH1_BASE_HUM:
                    # TODO: Implement base humidity handling
                    continue
                case self.CH1_BASE_TEMP:
                    # TODO: Implement base temperature handling
                    continue
                case self.CH2_BASE_HUM:
                    # TODO: Implement base humidity handling
                    continue
                case self.CH2_BASE_TEMP:
                    # TODO: Implement base temperature handling
                    continue
                case self.CHECKSUM:
                    # Write to DB and exit
                    # TODO: Implement DB write
                    break
                case self.EOF:
                    raise EOFError("Unexpected end of file while reading header")
                case _:
                    # TODO: Implement data reading logic
                    continue
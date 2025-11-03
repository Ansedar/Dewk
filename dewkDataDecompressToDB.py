from unittest import case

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
    def __init__(self, data):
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


# End init

    def __del__(self):
        self.openFile.close()
    def get_header_info(self):
        header_info = dict( header=b'', # One byte specifying log format version. (Not used)
                            recopt=b'', # One byte specifying recording options.
                            alarms=b'',
                            dattim=QDateTime(),
                            interv=0,
                            resolu=0,
                            intres=b'',
                            senone=[''] * 3,
                            sentwo=[''] * 3,
                            instru=[''] * 3
                           )
        while True:
            read_byte = self.openFile.read(1)
            match read_byte:
                case self.INSTRUMENT_ID:
                    # get instrument id
                    header_info['instru'] = self.three_strings()
                    continue
                case self.SENSOR_1_ID:
                    # get sensor 1 id
                    header_info['senone'] = self.three_strings()
                    continue
                case self.SENSOR_2_ID:
                    # get sensor 2 id
                    header_info['sentwo'] = self.three_strings()
                    continue
                case self.RECORDING_OPTION:
                    # get recording option
                    header_info['recopt'] = self.openFile.read(1)
                    continue
                case self.INTERVAL_RESOLUTION:
                    # get interval and resolution
                    header_info['interv'] = self.TIME_INTERVAL_LIST[int.from_bytes(self.openFile.read(1), 'big')]
                    header_info['resolu'] = int.from_bytes(self.openFile.read(1), 'big')
                    continue
                case self.DATE_TIME:
                    # get date time
                    dt = self.date_time()
                    header_info['dattim'] = QDateTime(dt['year'],dt['month'],dt['day'],dt['hour'],dt['minute'],dt['second'])
                    continue
                case self.ALARM_SETTINGS:
                    # get alarm settings
                    header_info['alarms'] = self.openFile.read(28)
                    continue
                case self.END_HEADER:
                    return header_info

    def read_header_start(self):
        while True:
            this_byte = self.openFile.read(1)
            if this_byte == self.START_HEADER:
                self.openFile.read(1)
                return True
            elif this_byte == self.EOF:
                print('dewkDataDecompressToDB - - EOF')
                return False
            else:
                continue

    def start(self):
        temp = []
        hum = []
        rec_len = 0
        # the initial header read
        if self.read_header_start():
            header_info = self.get_header_info()
        while True:
            read_byte = self.openFile.read(1)
            match read_byte:
                case self.START_HEADER:
                    header_info = self.get_header_info()
                    continue
                case self.CH1_BASE_HUM:

                    continue
                case self.CH1_BASE_TEMP:
                    continue
                case self.CH2_BASE_HUM:
                    continue
                case self.CH2_BASE_TEMP:
                    continue
                case self.CHECKSUM:
                    #write to DB
                    break
                case _:
                    match rec_len % rec_opts_number:
                        case 0:
                            current_rec_opt[] = self.openFile.read(1) mathl;fkds;
                            break
                        case 1:
                            break
                        case 2:
                            break
                        case 3:
                            break
                    continue

    def three_strings(self):
        string_number = 0
        ts = [b''] * 3
        while True:
            b = self.openFile.read(1)
            match b:
                case b'\x00':
                    if string_number > 1:
                        break
                    # save string
                    # count time
                    string_number += 1
                case _:
                    # add to string
                    ts[string_number] += b
        ## Convert bytes to string
        ts = [undecoded_bytes.decode() for undecoded_bytes in ts]
        return ts

    def date_time(self):
        d_t = self.openFile.read(6)
        ymdhms = {
            'year': 2000,
            'month': 0,
            'day': 0,
            'hour': 0,
            'minute': 0,
            'second': 0
        }
        for n, t in enumerate(ymdhms):
            ymdhms[t] += d_t[n]
        return ymdhms

    def base(self):
        # collect new base value for data and returns float value
        n = f"{
        int.from_bytes(self.openFile.read(1), 'big')
        }.{
        int.from_bytes(self.openFile.read(1), 'big')
        }"
        return float(n)

if __name__ == '__main__':
    dewk = DecompressToDB('C:/Users/sanan/PycharmProjects/PythonProject/dewkData/2023-01-01_00-00-00.dewk')
    dewk.start()
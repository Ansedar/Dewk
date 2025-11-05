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
        #                          00 01 02 03  04  05  06  07   08   09   0A   0B    0C    0D
        self.TIME_INTERVAL_LIST = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1200, 1800, 3600]
        # Table below used beginning at line 275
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
        self.openFile = open(file_path, "br")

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
    # get_header_info function will be used each time a new header is found while reading the dump file.
    def get_header_info(self):
        # Init of header_info dictionary contains all the information from the header
        header_info = dict( 
                            header=b'', # One byte specifying log format version.
                            recopt=b'', # One byte specifying recording options.
                            alarms=b'', # 28 bytes specifying alarm settings, upper and lower limits for tolerances. (Not a priority)
                            dattim=QDateTime(), # 6 bytes specifying the date and time of the first measurement. !mportant
                            interv=0, # Seconds between measurements. (minimum is 1 second, 0 is not valid)
                            tmp_res=0, # Number of decimal places for temperature. (Default 2)
                            hum_res=0, # Number of decimal places for humidity. (Default 1)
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
                    header_info['interv'] = self.TIME_INTERVAL_LIST[int.from_bytes(self.openFile.read(1), 'big')]
                    hum_and_tmp_res = self.openFile.read(1)
                    # The second hex digit is the resolution for temperature, and the first is the resolution for humidity.
                    # The resolution is an integer indicating the number of decimal places.
                    header_info['tmp_res'] = int(hum_and_tmp_res.hex()[1],16)
                    header_info['hum_res'] = int(hum_and_tmp_res.hex()[0],16)
                    continue
                case self.DATE_TIME:
                    # get date time
                    dt = self.openFile_and_read_date_time()
                    header_info['dattim'] = QDateTime(dt['year'],dt['month'],dt['day'],dt['hour'],dt['minute'],dt['second'])
                    print(header_info['dattim'])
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
                #return False
            else:
                continue
    def base(self):
        #   collect new base value for data and returns float value
        #   Reads the base value for data from the file, which is used to interpret data by
        #   providing a point of reference for temperature and humidity to add or subtract
        #   from using 16-bit signed integers. (Hint: Use self.to_signed_integer static method)
        n = f"{
        int.from_bytes(self.openFile.read(1), 'big')
        }.{
        int.from_bytes(self.openFile.read(1), 'big')
        }"
        return float(n)
#   It returns a list of three strings.
    def openFile_and_read_three_strings(self):
        _string_number = 0
        ts = [b''] * 3
        while True:
            b = self.openFile.read(1)
            match b:
                case b'\x00':
                    if _string_number > 1:
                        break
                    # save string
                    # count time
                    _string_number += 1
                case _:
                    # add to string
                    ts[_string_number] += b
        ## Convert bytes to string
        ts = [undecoded_bytes.decode() for undecoded_bytes in ts]
        return ts
#   It returns a dictionary with the date and time.
    def openFile_and_read_date_time(self):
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

    def is_data_intact(self, filename):
        with open(filename, "br") as infile:
            data_blocks = []
            filesum = ''
            while True:
                # Read first byte
                read_byte = infile.read(1)
                # Check EOF
                if read_byte == self.EOF:
                    break
                # Add byte to data block list
                if read_byte != self.CHECKSUM:
                    data_blocks.append(read_byte)
                # Calculate checksum and compare with stored checksum
                else:
                    filesum = infile.read(4)
                    checksum = hex(sum(int.from_bytes(x, byteorder='big') for x in data_blocks))[2:].zfill(4)
                    if checksum.upper() == filesum.decode().upper():
                        return True
                    else:
                        return False

    #   Main function where the show happens
    def start(self):
        read_turn = dict(
            ch1t=-1,
            ch1h=-1,
            ch2t=-1,
            ch2h=-1
        )
        ch1_new_tmp = None
        ch1_new_hum = None
        ch2_new_tmp = None
        ch2_new_hum = None
        current_ch1_base_tmp = 0.0
        current_ch1_base_hum = 0.0
        current_ch2_base_tmp = 0.0
        current_ch2_base_hum = 0.0
        temp1 = []
        temp2 = []
        hum1 = []
        hum2 = []
        rec_len = 0
        num_of_read_opts = 0  # needs to be at least 1 max 4 for options ch1 temp & hum and ch2 temp & hum
        header_info = None
        # the initial header read
        if self.read_header_start():
            header_info = self.get_header_info()
        else:
            raise ValueError("No valid header found")
        ######################################
        # calculates decimal places for t temperature and h humidity from header_info which
        # provides the number of decimal places for temperature and humidity as an integer.
        # dec_places_t results in a float number that is a negative power of base 10 (eg. 0.01)
        dec_places_t = 10 ** - header_info['tmp_res']
        # dec_places_h results to a float that represents the number of decimal places for humidity
        dec_places_h = 10 ** - header_info['hum_res']

        # This code snippet changes the values in read_turn dictionary based on the header_info['recopt'] byte by
        # assigning an ordinal number to each reading option if the bit in the byte corresponding to the
        # positional corresponding order of that option is 1 (true).
        # Refer to table below line 57
        recopt_info = ''.join(f'{byte:08b}' for byte in header_info["recopt"])[::-1]
        for i, option in enumerate(read_turn.keys()):
            if recopt_info[i] == '1':
                read_turn[option] = num_of_read_opts
                num_of_read_opts += 1

        while True:
            read_byte = self.openFile.read(1)
            match read_byte:
                case self.START_HEADER:
                    header_info = self.get_header_info()
                    continue
                case self.CH1_BASE_TEMP:
                    current_ch1_base_tmp = self.base()
                    continue
                case self.CH1_BASE_HUM:
                    current_ch1_base_hum = self.base()
                    continue
                case self.CH2_BASE_TEMP:
                    current_ch2_base_tmp = self.base()
                    continue
                case self.CH2_BASE_HUM:
                    current_ch2_base_hum = self.base()
                    continue
                case self.CHECKSUM:
                    # Write to DB and exit
                    # TODO: Implement DB write
                    date_start = header_info['dattim'].date()
                    time = header_info['dattim'].time()
                    d_time = time.second()

                    def get_value_or_default(item):
                        try:
                            if item:
                                return item
                            else:
                                return '0'
                        except:
                            return '0'
# TODO fix this list goes out of range also what's done whit the 4 lists?
                    for n in range(rec_len):
                        fdata = {
                            'IMod': header_info['instru'][0],  # .decode(),
                            'ISN': header_info['instru'][1],  # .decode(),
                            'IVer': header_info['instru'][2],  # .decode(),
                            'Mod1': header_info['senone'][0],  # .decode(),
                            'SN1': header_info['senone'][1],  # .decode(),
                            'ID1': header_info['senone'][2],  # .decode(),
                            'Mod2': header_info['sentwo'][0],  # .decode(),
                            'SN2': header_info['sentwo'][1],  # .decode(),
                            'ID2': header_info['sentwo'][2],  # .decode(),
                            'Date': header_info['dattim'].date().toString('yyyy-MM-dd'),
                            'Time': header_info['dattim'].time().addSecs(d_time).toString('hhmm'),
                            'S1Temp': get_value_or_default(temp1[n]),
                            'S1Humi': get_value_or_default(hum1[n]),
                            'S2Temp': get_value_or_default(temp2[n]),
                            'S2Humi': get_value_or_default(hum2[n]),
                            'RecOpt': header_info['recopt'].hex(),
                            'Alarms': header_info['alarms'].hex()
                        }
                        d_time += header_info['interv']
                        # intd_data_dics_block_list.append(fdata)  ######### last poijn
                        print(fdata)
                    del get_value_or_default
                case self.EOF:
                    raise EOFError("Unexpected end of file while reading header")
                case _:
                    # TODO: Implement data reading logic
                    # Calculates temperature measurement by taking the base value (eg. 24.13) and adding a signed integer value
                    # multiplied with the (float) resolution (eg. -12 * 0.01= -0.12) resulting in a new float temperature value
                    # (eg. 24.13 + (-0.12) = 24.01).

                    if rec_len % num_of_read_opts == read_turn['ch1t']:
                        ch1_new_tmp = current_ch1_base_tmp + dec_places_t * int.from_bytes(read_byte, byteorder='big',
                                                                                           signed=True)
                        temp1.append(round(ch1_new_tmp, header_info['tmp_res']))
                    elif rec_len % num_of_read_opts == read_turn['ch1h']:
                        ch1_new_hum = current_ch1_base_hum + dec_places_h * int.from_bytes(read_byte, byteorder='big',
                                                                                           signed=True)
                        hum1.append(round(ch1_new_hum, header_info['hum_res']))
                    elif rec_len % num_of_read_opts == read_turn['ch2t']:
                        ch2_new_tmp = current_ch2_base_tmp + dec_places_t * int.from_bytes(read_byte, byteorder='big',
                                                                                           signed=True)
                        temp2.append(round(ch2_new_tmp, header_info['tmp_res']))
                    elif rec_len % num_of_read_opts == read_turn['ch2h']:
                        ch2_new_hum = current_ch2_base_hum + dec_places_t * int.from_bytes(read_byte, byteorder='big',
                                                                                           signed=True)
                        hum2.append(round(ch2_new_hum, header_info['hum_res']))
                    else:
                        print('idk')
                    rec_len += 1
                    continue


if __name__ == '__main__':
    dewk = DecompressToDB('C:/Users/sanan/PycharmProjects/PythonProject/dewkData/test.loo')
    dewk.start()
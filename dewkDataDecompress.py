import os

from PyQt6.QtCore import QDateTime
#from dewkdb import DewkDB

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
# DICTIONARY
#       Block: one block consist of data from header to the end of the data stram that follows it and ends with a new header
# or checksum.
#

class DecompressToDB:
    def __init__(self, file_path):
        self.is_job_done = False
        self.final_data = dict()  # [header_date: temporary_data_block]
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

        #self.B_ONE_SEC = b'\x00'
        #self.B_TWO_SEC = b'\x01'
        #self.B_FIVE_SEC = b'\x02'
        #self.B_TEN_SEC = b'\x03'
        #self.B_FIFTEEN_SEC = b'\x04'
        #self.B_THIRTY_SEC = b'\x05'
        #self.B_ONE_MIN = b'\x06'
        #self.B_TWO_MIN = b'\x07'
        #self.B_FIVE_MIN = b'\x08'
        #self.B_TEN_MIN = b'\x09'
        #self.B_FIFTEEN_MIN = b'\x0A'
        #self.B_TWENTY_MIN = b'\x0B'
        #self.B_THIRTY_MIN = b'\x0C'
        #self.B_ONE_HOUR = b'\x0D'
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
        self.openFile = open(file_path, "rb")

        self.start_datetime = False
        self.collected_data = [[], []]
        # self.intd_data_dics_block_list = []
        self.ir = [0] * 2
        self.file_path = file_path

# End init

    def __del__(self):
        if hasattr(self, 'openFile') and self.openFile:
            self.openFile.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if hasattr(self, 'openFile') and self.openFile:
            self.openFile.close()
        return False
    #   Main function where the show happens
    def start(self):
        header_found = False
        # ____ _____ ____  ____ _____
        # / ___Y__ __Y  _ \/  __Y__ __\
        # |    \ / \ | / \||  \/| / \
        # \___ | | | | |-|||    / | |
        # \____/ \_/ \_/ \|\_/\_\ \_/
        # each header iteration will add a new dictionary to the final_data, and one time at checksum final_data[temporary_data_block['date']] = temporary_data_block

        temporary_data_block = dict()
        temporary_data_lists = dict()
        while True:
            read_byte = self.openFile.read(1)
            match read_byte:
                # if matches header settings will change such as datetime serials and IDs
                # since each header has its own final_data and range it will override the previous header_info thus now
                # this portion will start adding the header information for each measurement and calculating
                # the actual datetime for each measurement using header_info['interv']
                case self.START_HEADER:
                    # if a new temporary datablock is available, add it to the final_data dictionary with the date the
                    # matching header begins with as the key
                    # add read block to final_data
                    if header_found:
                        self.final_data[
                            temporary_data_block[
                                'Date'
                            ].toString('yyyy-MM-dd') + temporary_data_block[
                                'Time'
                            ].toString('hhmm')
                        ] = self.merge_new_data(temporary_data_block, temporary_data_lists)

                    #  _  _             _
                    # | || |___ __ _ __| |___ _ _
                    # | __ / -_) _` / _` / -_) '_|
                    # |_||_\___\__,_\__,_\___|_|
                    dec_places = dict()
                    read_turn = dict(
                        ch1t=-1,
                        ch1h=-1,
                        ch2t=-1,
                        ch2h=-1
                    )
                    temporary_data_lists = dict(
                        ch1t=list(),
                        ch1h=list(),
                        ch2t=list(),
                        ch2h=list()
                    )
                    current_base = dict(
                        ch1t=0.0,
                        ch1h=0.0,
                        ch2t=0.0,
                        ch2h=0.0
                    )

                    rec_len = 0
                    num_of_read_opts = 0  # needs to be at least 1 max 4 for options ch1 temp & hum and ch2 temp & hum
                    # header_info = None
                    # the initial header read
                    if self.read_header_version_ok():
                        header_info = self.get_header_info()
                        header_found = True
                    else:
                        raise ValueError("No valid header found")
                    temporary_data_block = {
                        'IMod': header_info['instru'][0],  # .decode(),
                        'ISN': header_info['instru'][1],  # .decode(),
                        'IVer': header_info['instru'][2],  # .decode(),
                        'Mod1': header_info['senone'][0],  # .decode(),
                        'SN1': header_info['senone'][1],  # .decode(),
                        'ID1': header_info['senone'][2],  # .decode(),
                        'Mod2': header_info['sentwo'][0],  # .decode(),
                        'SN2': header_info['sentwo'][1],  # .decode(),
                        'ID2': header_info['sentwo'][2],  # .decode(),
                        'Date':header_info['dattim'].date(),#.toString('yyyy-MM-dd'),
                        'Time':header_info['dattim'].time(),#.addSecs(d_time).toString('hhmm'),
                        'interval': header_info['interv'],
                        'RecOpt': header_info['recopt'].hex(),
                        'Alarms': header_info['alarms'].hex()
                    }

                    ######################################
                    # calculates decimal places for t temperature and h humidity from header_info which
                    # provides the number of decimal places for temperature and humidity as an integer.
                    # dec_places_t results in a float number that is a negative power of base 10 (e.g. 0.01)
                    if not header_info['tmp_res'] < 0:
                        dec_places["t"] = 10 ** - header_info['tmp_res']
                    else:
                        raise ValueError("No resolution for temperature")
                    # dec_places_h results to a float that represents the number of decimal places for humidity
                    #    dec_places["h"] = 10 ** - header_info['hum_res']
                    if not header_info['hum_res'] < 0:
                        dec_places["h"] = 10 ** - header_info['hum_res']
                    else:
                        raise ValueError("No resolution for humidity")
                    #################################################
                    # This code snippet changes the values in read_turn dictionary based on the header_info['recopt'] byte by
                    # assigning an ordinal number to each reading option if the bit in the byte corresponding to the
                    # positional corresponding order of that option is 1 (true).
                    # Refer to the table below line 57
                    recopt_info = ''.join(f'{byte:08b}' for byte in header_info["recopt"])[::-1]
                    # recopt_info = header_info['recopt'] -->> "01010101"
                    for i, option in enumerate(read_turn.keys()): # keys = ['ch1t', 'ch1h', 'ch2t', 'ch2h']
                        if recopt_info[i] == '1':
                            read_turn[option] = num_of_read_opts
                            num_of_read_opts += 1



                    # this will add the optional 1 to 4 keys containing an array of measurements that
                    # are related to the header final_data above
                    # adds the below keys to the temporary_data_block dictionary
                    # temporary_data_block['ch1t']
                    # temporary_data_block['ch1h']
                    # temporary_data_block['ch2t']
                    # temporary_data_block['ch2h']

                    continue
                # outside headers will get any final_data or change bases
                case self.CH1_BASE_TEMP:
                    if 'current_base' in locals() and header_found:
                        # noinspection PyUnboundLocalVariable
                        current_base['ch1t'] = self.base()
                    continue
                case self.CH1_BASE_HUM:
                    if 'current_base' in locals() and header_found:
                        # noinspection PyUnboundLocalVariable
                        current_base['ch1h'] = self.base()
                    continue
                case self.CH2_BASE_TEMP:
                    if 'current_base' in locals() and header_found:
                        # noinspection PyUnboundLocalVariable
                        current_base['ch2t'] = self.base()
                    continue
                case self.CH2_BASE_HUM:
                    if 'current_base' in locals() and header_found:
                        # noinspection PyUnboundLocalVariable
                        current_base['ch2h'] = self.base()
                    continue
                # CHECKSUM case will end this process and write all final_data collected to database
                # TODO make logic to organize collected final_data and write to DB
                case self.CHECKSUM:
                    if not header_found:
                        raise ValueError("Checksum found before header")
                    #   ___ _           _    ___
                    #  / __| |_  ___ __| |__/ __|_  _ _ __
                    # | (__| ' \/ -_) _| / /\__ \ || | '  \
                    #  \___|_||_\___\__|_\_\|___/\_,_|_|_|_|
                    # if a new temporary datablock is available, add it to the final_data dictionary with the date the
                    # matching header begins with as the key

                        # add the block before the checksum to final_data
                        # since this was supposed to be the header's action.
                    self.final_data[
                        temporary_data_block[
                            'Date'
                        ].toString('yyyy-MM-dd') + temporary_data_block[
                            'Time'
                        ].toString('hhmm')
                    ] = self.merge_new_data(temporary_data_block, temporary_data_lists)
                    # Write temporary_data_block to DB and exit
                     # this pretends to be the DB write TODO actual DB logic and write
                    for key in self.final_data.keys():
                        print(self.final_data[key])
                    #.addSecs(d_time).toString('hhmm')
                    # .toString('yyyy-MM-dd')
                    # from here should delete temporary dump file used to to interpret data and exit if successful
                    self.is_job_done = True
                    del self.openFile, temporary_data_block, temporary_data_lists, header_info, read_turn, dec_places, current_base, rec_len, num_of_read_opts
                    break
                case self.EOF:
                    raise EOFError("Unexpected end of file while reading header")
                case _:
                    if not header_found:
                        raise ValueError("Unexpected byte while looking for header")
                    #  ___       __           _ _
                    # |   \ ___ / _|__ _ _  _| | |_
                    # | |) / -_)  _/ _` | || | |  _|
                    # |___/\___|_| \__,_|\_,_|_|\__|
                    #
                    # determines which key to add measurement based on the read_turn dictionary then
                    # Calculates temperature measurement by taking the base value (eg. 24.13) and adding a signed integer value
                    # multiplied with the (float) resolution (eg. -12 * 0.01= -0.12) resulting in a new float temperature value
                    # (eg. 24.13 + (-0.12) = 24.01).
                    try:
                        # noinspection PyUnboundLocalVariable
                        if rec_len % num_of_read_opts == read_turn['ch1t']:
                            key = 'ch1t'
                        elif rec_len % num_of_read_opts == read_turn['ch1h']:
                            key = 'ch1h'
                        elif rec_len % num_of_read_opts == read_turn['ch2t']:
                            key = 'ch2t'
                        elif rec_len % num_of_read_opts == read_turn['ch2h']:
                            key = 'ch2h'
                        else:
                            print('nah')
                            continue
                    except ValueError:
                        print(
                            f'Error while reading {self.file_path} record length: {rec_len};'
                            f' read_turn: {read_turn}; num_of_read_opts: {num_of_read_opts}'
                        )
                    # based on the key, add the measurement to the dictionary temporary_data_lists's list of
                    # the corresponding key 'ch1t', 'ch1h', 'ch2t', or 'ch2h'.
                    # noinspection PyUnboundLocalVariable
                    temporary_data_lists[key].append(
                        # Round the result of the calculation to the number of decimal places specified in the header.
                        round(
                            # Calculates temperature or humidity as described above
                            # noinspection PyUnboundLocalVariable
                            current_base[key] + dec_places[key[-1:]] * int.from_bytes(
                                read_byte, byteorder='big', signed=True
                            ),
                            # noinspection PyUnboundLocalVariable
                            header_info['tmp_res'] if key[-1:] == 't' else header_info['hum_res']
                        )
                    )

                    #place = int(rec_len / num_of_read_opts)
                    #print(temporary_data_lists[key][place])
                    rec_len += 1
                    continue
    def write_to_db(self):
        pass
    @staticmethod
    def merge_new_data(temporary_data_block, temporary_data_lists):
        # if a new set of measurements is available, add it to the temporary datablock
        # this step is important because depending on what reading option is used the final_data lists will vary
        # some of the data might not be used so it's not necessary to add it to the final output
        if temporary_data_lists:
            for key in temporary_data_lists.keys():
                if not temporary_data_lists[key] == []:
                    temporary_data_block[key] = temporary_data_lists[key]
        return temporary_data_block
    def get_data(self):
        #returns unexpanded data
        return self.final_data
    @staticmethod
    def expand_data_block(self, temp_data_list, temporary):
        temp_data = temp_data_list + temporary
        return temp_data



########################################################################################################################
    #   ░███    ░██         ░██              ░██████    ░██████     ░██████   ░███████
    #  ░██░██   ░██         ░██             ░██   ░██  ░██   ░██   ░██   ░██  ░██   ░██
    # ░██  ░██  ░██         ░██            ░██        ░██     ░██ ░██     ░██ ░██    ░██
    # ░█████████ ░██         ░██            ░██  █████ ░██     ░██ ░██     ░██ ░██    ░██    #░██
    # ░██    ░██ ░██         ░██            ░██     ██ ░██     ░██ ░██     ░██ ░██    ░██
    # ░██    ░██ ░██         ░██             ░██  ░███  ░██   ░██   ░██   ░██  ░██   ░██
    # ░██    ░██ ░██████████ ░██████████      ░█████░█   ░██████     ░██████   ░███████      #░██  Down here
########################################################################################################################
    # get_header_info function will be used each time a new header is found while reading the dump file.
    def get_header_info(self):
        # Init of header_info dictionary contains all the information from the header
        header_info = dict(
            recopt=b'',  # One byte specifying recording options.
            alarms=b'',
            # 28 bytes specifying alarm settings, upper and lower limits for tolerances. (Not a priority)
            dattim=QDateTime(),  # 6 bytes specifying the date and time of the first measurement. !mportant
            interv=0,  # Seconds between measurements. (minimum is 1 second, 0 is not valid)
            tmp_res=-1,  # Number of decimal places for temperature. (Default 2)
            hum_res=-1,  # Number of decimal places for humidity. (Default 1)
            senone=[''] * 3,  # Three strings specifying the sensor 1 Model, Serial, Nickname (ID).
            sentwo=[''] * 3,  # Three strings specifying the sensor 2 Model, Serial, Nickname (ID).
            instru=[''] * 3  # Three strings specifying the instrument Model, Serial, Firmware Version.
        )
        while True:
            read_byte = self.openFile.read(1)
            match read_byte:
                case self.INSTRUMENT_ID:
                    # get instrument id
                    header_info['instru'] = self.open_file_and_read_three_strings()
                    continue
                case self.SENSOR_1_ID:
                    # get sensor 1 id
                    header_info['senone'] = self.open_file_and_read_three_strings()
                    continue
                case self.SENSOR_2_ID:
                    # get sensor 2 id
                    header_info['sentwo'] = self.open_file_and_read_three_strings()
                    continue
                case self.RECORDING_OPTION:
                    # get recording option
                    header_info['recopt'] = self.openFile.read(1)
                    continue
                case self.INTERVAL_RESOLUTION:
                    # get interval and resolution
                    interval_byte = int.from_bytes(self.openFile.read(1), byteorder='big')
                    if interval_byte < 13:
                        header_info['interv'] = self.TIME_INTERVAL_LIST[interval_byte]
                    else:
                        raise ValueError("Invalid interval")
                    hum_and_tmp_res = self.openFile.read(1)
                    # The second hex digit is the resolution for temperature, and the first is the resolution for humidity.
                    # The resolution is an integer indicating the number of decimal places.
                    header_info['tmp_res'] = int(hum_and_tmp_res.hex()[1], 16)
                    header_info['hum_res'] = int(hum_and_tmp_res.hex()[0], 16)
                    del (interval_byte, hum_and_tmp_res)
                    continue
                case self.DATE_TIME:
                    # get date time
                    dt = self.open_file_and_read_date_time()
                    header_info['dattim'] = QDateTime(dt['year'], dt['month'], dt['day'], dt['hour'], dt['minute'],
                                                      dt['second'])
                    del dt
                    continue
                case self.ALARM_SETTINGS:
                    # TODO handle and calculate alarm settings
                    # get alarm settings
                    header_info['alarms'] = self.openFile.read(28)
                    continue
                case self.EOF:
                    raise EOFError("Unexpected end of file while reading header")
                case self.END_HEADER:
                    return header_info

    #   Used to get started with the first header only.
    def read_header_version_ok(self):
        while True:
            this_byte = self.openFile.read(1)
            if this_byte == b'\x02':
                return True
            elif this_byte == self.EOF:
                raise EOFError("Unexpected end of file while reading header")
                # return False
            elif this_byte:
                raise ValueError("Unsupported log format version")
            else:
                continue

    # it returns a float value for any base value from 2 bytes on file.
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
    def open_file_and_read_three_strings(self):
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
    def open_file_and_read_date_time(self):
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

    # Used to verify data integrity before interpreting the data
    def is_data_intact(self, filename):
        with open(filename, "br") as infile:
            data_blocks = []
            while True:
                # Read first byte
                read_byte = infile.read(1)
                # Check EOF
                if read_byte == self.EOF:
                    break
                # Add byte to data's list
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
    @staticmethod
    def delete_dumpfile(file_path):
        if os.path.exists(file_path):
            os.remove(file_path)
            print(f"{file_path} has been deleted.")


if __name__ == '__main__':
    dewk = DecompressToDB('C:/Users/sanan/PycharmProjects/PythonProject/dewkData/test.loo')
    dewk.start()
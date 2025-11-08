#from PyQt6.QtCore import QDateTime

class Interpreter:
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

        # self.B_ONE_SEC = b'\x00'
        # self.B_TWO_SEC = b'\x01'
        # self.B_FIVE_SEC = b'\x02'
        # self.B_TEN_SEC = b'\x03'
        # self.B_FIFTEEN_SEC = b'\x04'
        # self.B_THIRTY_SEC = b'\x05'
        # self.B_ONE_MIN = b'\x06'
        # self.B_TWO_MIN = b'\x07'
        # self.B_FIVE_MIN = b'\x08'
        # self.B_TEN_MIN = b'\x09'
        # self.B_FIFTEEN_MIN = b'\x0A'
        # self.B_TWENTY_MIN = b'\x0B'
        # self.B_THIRTY_MIN = b'\x0C'
        # self.B_ONE_HOUR = b'\x0D'
        #                          00 01 02 03  04  05  06  07   08   09   0A   0B    0C    0D
        self.TIME_INTERVAL_LIST = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1200, 1800, 3600]
        # Table below used beginning at line 275
        #    data           | Binary interpretation ( 1 is on, 0 is off ), case \x00 will never be used as it would mean no measurement is taken
        # RECORDING OPTIONS | sensor 1 temp | sensor 1 hum | sensor 2 temp | sensor 2 hum |
        self.T1 = b'\x01'  # █1               0               0              0
        self.H1 = b'\x02'  # 0              █1               0              0
        self.TH1 = b'\x03'  # █1              █1               0              0       1st most likely TBU
        self.T2 = b'\x04'  # 0               0              █1              0
        self.T1T2 = b'\x05'  # █1               0              █1              0
        self.H1T2 = b'\x06'  # 0              █1              █1              0
        self.TH1T2 = b'\x07'  # █1              █1              █1              0
        self.H2 = b'\x08'  # 0               0               0             █1
        self.T1H2 = b'\x09'  # █1               0               0             █1
        self.H1H2 = b'\x0a'  # 0              █1               0             █1
        self.TH1H2 = b'\x0b'  # █1              █1               0             █1
        self.TH2 = b'\x0c'  # 0               0              █1             █1       2nd most likely TBU
        self.T1TH2 = b'\x0d'  # █1               0              █1             █1
        self.H1TH2 = b'\x0e'  # 0              █1              █1             █1
        self.TH1TH2 = b'\x0f'  # █1              █1              █1             █1       3rd most likely TBU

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

import os
from dewkConstants import CHECKSUM_ZERO, TIME_INTERVAL_LIST, MarkerBytes, RecordingOption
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
    def interpret(self):
        pass

    def write_to_db(self):
        pass

    def get_data(self):
        if self.is_job_done:
            return self.final_data
        else:
            raise ValueError("dewkDataDecompress not done yet in Interpreter")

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
                case MarkerBytes.INSTRUMENT_ID:
                    # get instrument id
                    header_info['instru'] = self._open_file_and_read_three_strings()
                    continue
                case MarkerBytes.SENSOR_1_ID:
                    # get sensor 1 id
                    header_info['senone'] = self._open_file_and_read_three_strings()
                    continue
                case MarkerBytes.SENSOR_2_ID:
                    # get sensor 2 id
                    header_info['sentwo'] = self._open_file_and_read_three_strings()
                    continue
                case MarkerBytes.RECORDING_OPTION:
                    # get recording option
                    header_info['recopt'] = self.openFile.read(1)
                    continue
                case MarkerBytes.INTERVAL_RESOLUTION:
                    # get interval and resolution
                    interval_byte = int.from_bytes(self.openFile.read(1), byteorder='big')
                    if interval_byte < 13:
                        header_info['interv'] = TIME_INTERVAL_LIST[interval_byte]
                    else:
                        raise ValueError("Invalid interval")
                    hum_and_tmp_res = self.openFile.read(1)
                    # The second hex digit is the resolution for temperature, and the first is the resolution for humidity.
                    # The resolution is an integer indicating the number of decimal places.
                    header_info['tmp_res'] = int(hum_and_tmp_res.hex()[1], 16)
                    header_info['hum_res'] = int(hum_and_tmp_res.hex()[0], 16)
                    del (interval_byte, hum_and_tmp_res)
                    continue
                case MarkerBytes.DATE_TIME:
                    # get date time
                    dt = self._open_file_and_read_date_time()
                    header_info['dattim'] = QDateTime(dt['year'], dt['month'], dt['day'], dt['hour'], dt['minute'],
                                                      dt['second'])
                    del dt
                    continue
                case MarkerBytes.ALARM_SETTINGS:
                    # TODO handle and calculate alarm settings
                    # get alarm settings
                    header_info['alarms'] = self.openFile.read(28)
                    continue
                case MarkerBytes.EOF:
                    raise EOFError("Unexpected end of file while reading header")
                case MarkerBytes.END_HEADER:
                    return header_info

    #   Used to get started with the first header only.
    def _read_header_version_ok(self):
        while True:
            this_byte = self.openFile.read(1)
            if this_byte == b'\x02':
                return True
            elif this_byte == MarkerBytes.EOF:
                raise EOFError("Unexpected end of file while reading header")
                # return False
            elif this_byte:
                raise ValueError("Unsupported log format version")
            else:
                continue

    # it returns a float value for any base value from 2 bytes on file.
    def get_base(self):
        #   collect new base value for data and returns float value
        #   Reads the base value for data from the file, which is used to interpret data by
        #   providing a point of reference for temperature and humidity to add or subtract
        #   from using 16-bit signed integers. (Hint: Use self.to_signed_integer static method)
        n = f"""{
        int.from_bytes(self.openFile.read(1), 'big')
        }.{
        int.from_bytes(self.openFile.read(1), 'big')
        }"""
        return float(n)

    #   It returns a list of three strings.
    def _open_file_and_read_three_strings(self):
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
    def _open_file_and_read_date_time(self):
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
                if read_byte == MarkerBytes.EOF:
                    break
                # Add byte to data's list
                if read_byte != MarkerBytes.CHECKSUM:
                    data_blocks.append(read_byte)
                # Calculate checksum and compare with stored checksum
                else:
                    filesum = infile.read(4)
                    checksum = hex(sum(int.from_bytes(x, byteorder='big') for x in data_blocks))[2:].zfill(4)
                    if checksum.upper() == filesum.decode().upper():
                        return True
                    else:
                        return False

    def delete_dumpfile(self): #TODO: investigate implementation
        if not self.is_job_done:
            raise ValueError("Can't delete file: dewkDataDecompress not done yet in Interpreter")
        if os.path.exists(self.file_path):
            os.remove(self.file_path)
            return f"{self.file_path} has been deleted."
        else:
            return f"{self.file_path} does not exist."


if __name__ == '__main__':
    dewk = DecompressToDB('C:/Users/sanan/PycharmProjects/PythonProject/dewkData/test.loo')
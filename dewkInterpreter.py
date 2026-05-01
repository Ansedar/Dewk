# I don't know if this is needed yet needs testing
#from PyQt6.QtCore import QDateTime
import os

import dewkDataDecompress
from dewkConstants import CHECKSUM_ZERO, TIME_INTERVAL_LIST, MarkerBytes, RecordingOption

#  Example:
# if read_byte == MarkerBytes.START_HEADER.value:
#     ...
# if read_byte == MarkerBytes.CHECKSUM.value:
#     ...
# interval_seconds = TIME_INTERVAL_LIST[interval_code]

class Interpreter(dewkDataDecompress.DecompressToDB):


    def print_data(self):
        for key in self.final_data.keys():
            print(self.final_data[key])

    def start(self):
        current_base: dict[str, float]
        header_found = False
        temporary_data_block = dict()
        temporary_data_lists = dict()

        while True:
            read_byte = self.openFile.read(1)
            match read_byte:
                case MarkerBytes.START_HEADER:
                    if header_found:
                        self._save_data_block(temporary_data_block, temporary_data_lists)

                    (header_info,
                     dec_places,
                     read_turn,
                     temporary_data_lists,
                     current_base,
                     num_of_read_opts,
                     rec_len) = self._process_header()

                    header_found = True
                    temporary_data_block = self._build_temporary_data_block(header_info)
                    continue

                case MarkerBytes.CH1_BASE_TEMP:
                    try:
                        self._update_base_value(header_found, current_base, 'ch1t')
                    except ValueError:
                        print(f"Error while updating get_base value for ch1t in {self.file_path}")
                    continue
                case MarkerBytes.CH1_BASE_HUM:
                    self._update_base_value(header_found, current_base, 'ch1h')
                    continue
                case MarkerBytes.CH2_BASE_TEMP:
                    self._update_base_value(header_found, current_base, 'ch2t')
                    continue
                case MarkerBytes.CH2_BASE_HUM:
                    self._update_base_value(header_found, current_base, 'ch2h')
                    continue

                case MarkerBytes.CHECKSUM:
                    if not header_found:
                        raise ValueError("Checksum found before header")

                    self._save_data_block(temporary_data_block, temporary_data_lists)

                    self.is_job_done = True
                    del self.openFile, temporary_data_block, temporary_data_lists, header_info, read_turn, dec_places, current_base, rec_len, num_of_read_opts
                    break

                case MarkerBytes.EOF:
                    raise EOFError("Unexpected end of file while reading header")

                case _:
                    if not header_found:
                        raise ValueError("Unexpected byte while looking for header")

                    rec_len = self._process_data_byte(
                        read_byte, rec_len, num_of_read_opts, read_turn,
                        temporary_data_lists, current_base, dec_places, header_info
                    )
                    continue

    def _process_header(self):
        """Process header and return all necessary data structures."""
        if not self._read_header_version_ok():
            raise ValueError("No valid header found")

        header_info = self.get_header_info()
        dec_places, read_turn, temporary_data_lists, current_base, num_of_read_opts, rec_len = self._initialize_header_data_structures()

        dec_places = self._calculate_decimal_places(header_info)
        num_of_read_opts = self._configure_read_options(header_info, read_turn)

        return header_info, dec_places, read_turn, temporary_data_lists, current_base, num_of_read_opts, rec_len

    @staticmethod
    def _merge_new_data(temporary_data_block, temporary_data_lists):
        # if a new set of measurements is available, add it to the temporary datablock
        # this step is important because depending on what reading option is used the final_data lists will vary
        # some of the data might not be used so it's not necessary to add it to the final output
        if temporary_data_lists:
            for key in temporary_data_lists.keys():
                if not temporary_data_lists[key] == []:
                    temporary_data_block[key] = temporary_data_lists[key]
        return temporary_data_block

    def _save_data_block(self, temporary_data_block, temporary_data_lists):
        """Save temporary data block to final_data with formatted key."""
        key = (temporary_data_block['Date'].toString('yyyy-MM-dd') +
               temporary_data_block['Time'].toString('hhmm'))
        self.final_data[key] = self._merge_new_data(temporary_data_block, temporary_data_lists)

    @staticmethod
    def _initialize_header_data_structures():
        """Initialize all data structures needed for header processing."""
        dec_places = dict()
        read_turn = dict(ch1t=-1, ch1h=-1, ch2t=-1, ch2h=-1)
        temporary_data_lists = dict(ch1t=list(), ch1h=list(), ch2t=list(), ch2h=list())
        current_base = dict(ch1t=0.0, ch1h=0.0, ch2t=0.0, ch2h=0.0)
        rec_len = 0
        num_of_read_opts = 0

        return dec_places, read_turn, temporary_data_lists, current_base, num_of_read_opts, rec_len

    @staticmethod
    def _calculate_decimal_places(header_info):
        """Calculate decimal places for temperature and humidity from header_info."""
        dec_places = dict()

        if header_info['tmp_res'] < 0:
            raise ValueError("No resolution for temperature")
        dec_places["t"] = 10 ** -header_info['tmp_res']

        if header_info['hum_res'] < 0:
            raise ValueError("No resolution for humidity")
        dec_places["h"] = 10 ** -header_info['hum_res']

        return dec_places

    @staticmethod
    def _configure_read_options(header_info, read_turn):
        """Configure a read_turn dictionary based on recording options byte."""
        recopt_info = ''.join(f'{byte:08b}' for byte in header_info["recopt"])[::-1]
        num_of_read_opts = 0

        for i, option in enumerate(read_turn.keys()):
            if recopt_info[i] == '1':
                read_turn[option] = num_of_read_opts
                num_of_read_opts += 1

        return num_of_read_opts

    @staticmethod
    def _build_temporary_data_block(header_info):
        """Build a temporary data block dictionary from header information."""
        return {
            'IMod': header_info['instru'][0],
            'ISN': header_info['instru'][1],
            'IVer': header_info['instru'][2],
            'Mod1': header_info['senone'][0],
            'SN1': header_info['senone'][1],
            'ID1': header_info['senone'][2],
            'Mod2': header_info['sentwo'][0],
            'SN2': header_info['sentwo'][1],
            'ID2': header_info['sentwo'][2],
            'Date': header_info['dattim'].date(),
            'Time': header_info['dattim'].time(),
            'interval': header_info['interv'],
            'RecOpt': header_info['recopt'].hex(),
            'Alarms': header_info['alarms'].hex()
        }

    def _update_base_value(self, header_found, current_base, key):
        """Update get_base value for the specified channel if header has been found."""
        current_base_is_init = 'current_base' in locals()
        if current_base_is_init and header_found:
            current_base[key] = self.get_base()
        else:
            raise ValueError(f"Base value found: {current_base_is_init}; header found: {header_found}")

    def _process_data_byte(self, read_byte, rec_len, num_of_read_opts, read_turn,
                           temporary_data_lists, current_base, dec_places, header_info):
        """Process a data byte and add a measurement to the appropriate list."""
        try:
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
                return rec_len
        except ValueError:
            print(
                f'Error while reading {self.file_path} record length: {rec_len};'
                f' read_turn: {read_turn}; num_of_read_opts: {num_of_read_opts}'
            )
            return rec_len

        measurement_value = current_base[key] + dec_places[key[-1:]] * int.from_bytes(
            read_byte, byteorder='big', signed=True
        )
        resolution = header_info['tmp_res'] if key[-1:] == 't' else header_info['hum_res']

        temporary_data_lists[key].append(round(measurement_value, resolution))

        return rec_len + 1

if __name__ == '__main__':
    dewk = Interpreter('C:/Users/sanan/PycharmProjects/PythonProject/dewkData/test.loo')
    dewk.start()
    dewkData = dewk.get_data()
    print(dewkData)
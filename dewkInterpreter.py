import os
from datetime import datetime

import dewkDataDecompress
from dewkConstants import MarkerBytes

# The Interpreter walks the .loo byte stream and turns it into decoded blocks.
# Low-level file reads (headers, base values, checksum) live in the parent
# DecompressToDB; this class drives the state machine and the offset math.


class Interpreter(dewkDataDecompress.DecompressToDB):

    def to_db_blocks(self):
        """Yield Qt-free dicts ready for DewkDB.store_blocks().

        Each yielded block:
            {
              'instrument': {'model', 'serial', 'version'},
              'sensors': [ {channel, model, serial, nickname, temperature, humidity}, x2 ],
              'interval': <seconds between readings>,
              'start':    <datetime of the first reading in the block>,
            }

        Kept free of Qt types so the DB layer never needs PyQt6.
        """
        if not self.is_job_done:
            raise ValueError("Interpreter has not finished; call start() first")

        for block in self.final_data.values():
            qdate, qtime = block['Date'], block['Time']
            start = datetime(
                qdate.year(), qdate.month(), qdate.day(),
                qtime.hour(), qtime.minute(), qtime.second(),
            )
            yield {
                'instrument': {
                    'model': block['IMod'],
                    'serial': block['ISN'],
                    'version': block['IVer'],
                },
                'sensors': [
                    {
                        'channel': '1',
                        'model': block['Mod1'],
                        'serial': block['SN1'],
                        'nickname': block['ID1'],
                        'temperature': block.get('ch1t', []),
                        'humidity': block.get('ch1h', []),
                    },
                    {
                        'channel': '2',
                        'model': block['Mod2'],
                        'serial': block['SN2'],
                        'nickname': block['ID2'],
                        'temperature': block.get('ch2t', []),
                        'humidity': block.get('ch2h', []),
                    },
                ],
                'interval': block['interval'],
                'start': start,
            }

    def start(self):
        header_found = False
        header_info = None
        current_base = None
        num_of_read_opts = 0
        dec_places = None
        read_turn = None
        rec_len = 0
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
                    self._update_base_value(header_found, current_base, 'ch1t', header_info)
                    continue
                case MarkerBytes.CH1_BASE_HUM:
                    self._update_base_value(header_found, current_base, 'ch1h', header_info)
                    continue
                case MarkerBytes.CH2_BASE_TEMP:
                    self._update_base_value(header_found, current_base, 'ch2t', header_info)
                    continue
                case MarkerBytes.CH2_BASE_HUM:
                    self._update_base_value(header_found, current_base, 'ch2h', header_info)
                    continue

                case MarkerBytes.CHECKSUM:
                    if not header_found:
                        raise ValueError("Checksum found before header")

                    self._save_data_block(temporary_data_block, temporary_data_lists)
                    self.is_job_done = True
                    break

                case MarkerBytes.EOF:
                    raise EOFError("Unexpected end of file while reading data")

                case _:
                    if not header_found:
                        raise ValueError("Unexpected byte while looking for header")

                    rec_len = self._process_data_byte(
                        read_byte, rec_len, num_of_read_opts, read_turn,
                        temporary_data_lists, current_base, dec_places, header_info
                    )
                    continue

    def _process_header(self):
        """Process a header block and return the data structures for its data."""
        if not self._read_header_version_ok():
            raise ValueError("No valid header found")

        header_info = self.get_header_info()
        (dec_places, read_turn, temporary_data_lists,
         current_base, num_of_read_opts, rec_len) = self._initialize_header_data_structures()

        dec_places = self._calculate_decimal_places(header_info)
        num_of_read_opts = self._configure_read_options(header_info, read_turn)
        if num_of_read_opts == 0:
            raise ValueError("No channel/parameters enabled in recording options")

        return header_info, dec_places, read_turn, temporary_data_lists, current_base, num_of_read_opts, rec_len

    @staticmethod
    def _merge_new_data(temporary_data_block, temporary_data_lists):
        # Only carry across the measurement lists that actually got data; which
        # lists are populated depends on the recording option in the header.
        if temporary_data_lists:
            for key in temporary_data_lists.keys():
                if temporary_data_lists[key]:
                    temporary_data_block[key] = temporary_data_lists[key]
        return temporary_data_block

    def _save_data_block(self, temporary_data_block, temporary_data_lists):
        """Save temporary data block to final_data with a formatted key."""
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
        """Calculate decimal-place scale factors for temperature and humidity."""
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
        """Configure read_turn from the recording-options bitmask byte.

        bit0=ch1 temp, bit1=ch1 hum, bit2=ch2 temp, bit3=ch2 hum. Each enabled
        parameter is assigned its position in the round-robin data stream.
        """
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

    def _update_base_value(self, header_found, current_base, key, header_info):
        """Read a new base value for the given channel and store it.

        The base is read at the resolution of the channel's parameter
        (temperature or humidity), which the header specifies separately.
        """
        if current_base is None or not header_found:
            raise ValueError(
                f"Base value found before header (header found: {header_found})")

        resolution = header_info['tmp_res'] if key.endswith('t') else header_info['hum_res']
        current_base[key] = self.get_base(resolution)

    def _process_data_byte(self, read_byte, rec_len, num_of_read_opts, read_turn,
                           temporary_data_lists, current_base, dec_places, header_info):
        """Process one data byte: an offset from the current base for one channel."""
        position_in_set = rec_len % num_of_read_opts
        if position_in_set == read_turn['ch1t']:
            key = 'ch1t'
        elif position_in_set == read_turn['ch1h']:
            key = 'ch1h'
        elif position_in_set == read_turn['ch2t']:
            key = 'ch2t'
        elif position_in_set == read_turn['ch2h']:
            key = 'ch2h'
        else:
            # Should not happen while read options are configured correctly.
            print(
                f'Unmapped data position in {self.file_path}: rec_len={rec_len}, '
                f'read_turn={read_turn}, num_of_read_opts={num_of_read_opts}'
            )
            return rec_len

        offset = int.from_bytes(read_byte, byteorder='big', signed=True)
        measurement_value = current_base[key] + dec_places[key[-1:]] * offset
        resolution = header_info['tmp_res'] if key[-1:] == 't' else header_info['hum_res']

        temporary_data_lists[key].append(round(measurement_value, resolution))
        return rec_len + 1


if __name__ == '__main__':
    import sys
    if len(sys.argv) != 2:
        print("usage: python dewkInterpreter.py <dump.loo>", file=sys.stderr)
        raise SystemExit(2)
    dewk = Interpreter(sys.argv[1])
    dewk.start()
    dewkData = dewk.get_data()
    print(dewkData)

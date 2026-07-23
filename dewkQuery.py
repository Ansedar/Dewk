"""Serial communication with the Fluke/Hart Scientific DewK 1620A.

The Query class talks SCPI-ish commands over RS-232 to pull logged data as a
binary .loo dump. It is designed so the GUI can surface problems instead of the
process exiting: every reachable failure raises DewkCommError, which the GUI
catches and reports.
"""
import configparser
import math

import serial


class DewkCommError(Exception):
    """Raised for any recoverable problem talking to the DewK device."""


class Query:
    CONFIG_FILE = "config.ini"

    def __init__(self, settings_section="default", overrides=None):
        # Reads config only. The port is NOT opened here so that constructing a
        # Query never blocks or raises just because the device is unplugged.
        # `overrides` lets a caller (e.g. the Preferences dialog) test settings
        # that have not been saved to config.ini yet, without touching the file.
        self.settings_section = settings_section
        self._load_config(settings_section, overrides)

        # Build the connection object closed; connect() opens it.
        self.serialConnection = serial.Serial()
        self._apply_config_to_connection()

    # ---- configuration -----------------------------------------------------
    def _load_config(self, section, overrides=None):
        config = configparser.ConfigParser()
        config.optionxform = str  # preserve camelCase keys (biteSize, timeOut, ...)
        if not config.read(self.CONFIG_FILE):
            raise DewkCommError(
                f"Could not read configuration file '{self.CONFIG_FILE}'."
            )
        if section not in config:
            raise DewkCommError(
                f"Configuration section '{section}' not found in {self.CONFIG_FILE}."
            )
        cfg = dict(config[section])
        if overrides:
            cfg.update({k: str(v) for k, v in overrides.items() if v is not None})
        try:
            self.PORT = cfg["port"]
            self.BAUD = int(cfg["baud"])
            self.PARITY = cfg["parity"]
            self.BITE_SIZE = int(cfg["biteSize"])
            self.STOP_BITS = int(cfg["stopBits"])
            self.TIMEOUT = float(cfg["timeOut"])
            self.XON_XOFF = self._config_bool(cfg.get("xOnOff", "0"))
            self.RTSCTS = self._config_bool(cfg.get("rtscts", "0"))
            self.encodingType = cfg.get("type", "utf-8")
            self.encodingError = cfg.get("error", "strict")
        except KeyError as missing:
            raise DewkCommError(
                f"Missing configuration key {missing} in section '{section}'."
            )
        except ValueError as bad:
            raise DewkCommError(f"Invalid configuration value: {bad}")

    @staticmethod
    def _config_bool(value):
        return str(value).strip().lower() in ("1", "true", "yes", "on")

    def _apply_config_to_connection(self):
        c = self.serialConnection
        c.port = self.PORT
        c.baudrate = self.BAUD
        c.bytesize = self.BITE_SIZE
        c.parity = self.PARITY
        c.stopbits = self.STOP_BITS
        c.timeout = self.TIMEOUT
        c.xonxoff = self.XON_XOFF
        c.rtscts = self.RTSCTS

    # ---- connection lifecycle ---------------------------------------------
    def connect(self):
        """Open the port and confirm the DewK is responding."""
        try:
            if self.serialConnection.is_open:
                self.serialConnection.close()
            self.serialConnection.open()
            # Flush any bytes left over from a previous (possibly aborted) dump
            # so the handshake below reads a fresh reply and not stale data.
            self.serialConnection.reset_input_buffer()
            self.serialConnection.reset_output_buffer()
        except serial.SerialException as e:
            raise DewkCommError(
                f"Could not open serial port '{self.PORT}': {e}. "
                f"Make sure the DewK is on and connected to {self.PORT}, and "
                f"that no other program (or a previous run) is holding the port."
            )
        if not self.dewk_init():
            self.close()
            raise DewkCommError(
                f"Opened {self.PORT} but the DewK did not respond as expected. "
                "Check the cable, that the port matches the device, and that "
                "the device is on."
            )
        return True

    def close(self):
        if self.serialConnection.is_open:
            self.serialConnection.close()

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False

    # ---- low-level I/O -----------------------------------------------------
    def say(self, msg=''):
        try:
            if not self.serialConnection.is_open:
                self.serialConnection.open()
            self.serialConnection.write(msg.encode())
            return True
        except serial.SerialException as e:
            raise DewkCommError(f"Failed to send command to DewK: {e}")

    def listen(self, bytesToRead=1, return_bytes=False):
        try:
            if not self.serialConnection.is_open:
                self.serialConnection.open()
            msg = self.serialConnection.read(size=bytesToRead)
        except serial.SerialException as e:
            raise DewkCommError(f"Failed to read from DewK: {e}")
        return msg if return_bytes else msg.decode()

    def listen_until(self, expecting=b'\r', bytesToRead=None, return_bytes=False):
        try:
            if not self.serialConnection.is_open:
                self.serialConnection.open()
            msg = self.serialConnection.read_until(expected=expecting, size=bytesToRead)
        except serial.SerialException as e:
            raise DewkCommError(f"Failed to read from DewK: {e}")
        return msg if return_bytes else msg.decode()

    def dewk_init(self):
        # Clear the input in case stale bytes are still queued, ask whether
        # continuous initiation is on, and read the whole reply line so a
        # trailing CR/LF or leftover byte can't be mistaken for the answer.
        if self.serialConnection.is_open:
            self.serialConnection.reset_input_buffer()
        self.say('INIT:CONT?\r\n')
        reply = self.listen_until(expecting=b'\n').strip()
        return reply.startswith('1')

    # ---- data record protocol ---------------------------------------------
    def open_data_range(self, datarange):
        # datarange format "yyyy,mm,dd,hh,mm,ss,yyyy,mm,dd,hh,mm,ss"
        self.say(f"DATA:RECORD:OPEN {datarange}\r\n")

    def leftToRead(self):
        self.say('DATA:RECORD:OPEN?\r\n')
        answer = self.listen_until(return_bytes=True)
        if len(answer) == 0:
            raise DewkCommError(
                "DewK reported no data for the selected range (empty response)."
            )
        try:
            return int(answer)
        except ValueError:
            raise DewkCommError(
                f"Unexpected response when asking how much data to read: {answer!r}"
            )

    def nextBlock(self):
        self.say("DATA:RECORD:READ?\r\n")

    def captureBlockSize(self):
        block_size = self.listen_until(expecting=b',', return_bytes=True)
        try:
            return int(block_size[:-1])
        except ValueError:
            raise DewkCommError(
                f"Could not read block size from DewK response: {block_size!r}"
            )

    def removeheader(self):
        # Discards the " #11 " style header that precedes each data block.
        return self.listen(bytesToRead=3, return_bytes=True)

    def readBlock(self, blockSize=256):
        return self.listen(blockSize, return_bytes=True)

    # ---- dump orchestration ------------------------------------------------
    def dumpDewk(self, datarange, progress_cb=None, phase_cb=None):
        """Pull the given date range into a .loo file and return its name.

        Optional callbacks let a caller (e.g. the GUI's background job) show
        progress without coupling this serial layer to Qt:
            phase_cb(text)          -- coarse stage updates ("Connecting…").
            progress_cb(done, total) -- per-block download progress.
        Both are plain callables and default to None (no-ops), so the CLI and
        tests are unaffected.
        """
        from datetime import datetime

        def _phase(text):
            if phase_cb:
                phase_cb(text)

        def _progress(done, total):
            if progress_cb:
                progress_cb(done, total)

        try:
            _phase("Connecting to the DewK…")
            self.connect()

            _phase("Requesting data from the DewK…")
            self.open_data_range(datarange)
            tot_to_read = self.leftToRead()
            # Each block is up to 256 data bytes preceded by a short header.
            tot_blocks = math.ceil(tot_to_read / 256)
            _progress(0, tot_blocks)

            filename = f'{datetime.now().strftime("%y%j%H%M%S")}.loo'
            with open(filename, 'bw') as dumpfile:
                for i in range(tot_blocks):
                    self.nextBlock()
                    size = self.captureBlockSize()
                    self.removeheader()
                    data_block = self.readBlock(size)
                    if data_block:
                        dumpfile.write(data_block)
                    _progress(i + 1, tot_blocks)
            return filename
        finally:
            self.close()


if __name__ == '__main__':
    try:
        q = Query()
        fn = q.dumpDewk("2024,10,19,0,0,0,2025,10,19,0,0,0")
        print(fn)
    except DewkCommError as err:
        print(f"DewK communication error: {err}")

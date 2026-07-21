# Comm
import configparser
import serial
import math
from PyQt6.QtCore import *
#from PyQt6.QtWidgets import *
# import os
# from termcolor import colored
# import subprocess
# import csv
#  import re
# import codecs
from datetime import datetime
from datetime import timedelta
#import xlsxwriter
# from xlsx1620format import ExcelFromCSV_1620A
# from interpreter import *
# import struct
# os.system('color')

import serial
from PyQt6.QtCore import *


programExit = False


class Query:
    def __init__(self):
        self.connectedSuccessfully = False
        selected_settings = "default"

        self.config = configparser.ConfigParser()
        files_read = self.config.read("config.ini")

        if not files_read:
            raise FileNotFoundError("config.ini was not found. Make sure it exists in the project directory.")

        if selected_settings not in self.config:
            raise KeyError(f"Missing [{selected_settings}] section in config.ini.")

        settings = self.config[selected_settings]

        self.PORT = settings.get("port", "").strip()
        self.BAUD = settings.getint("baud")
        self.PARITY = settings.get("parity", serial.PARITY_NONE).strip()
        self.BITE_SIZE = settings.getint("biteSize")
        self.STOP_BITS = settings.getint("stopBits")
        self.TIMEOUT = settings.getfloat("timeOut")
        self.XON_XOFF = settings.getboolean("xOnOff", fallback=False)
        self.RTSCTS = settings.getboolean("rtscts", fallback=False)

        self.encodingType = settings.get("type", "ASCII")
        self.encodingError = settings.get("error", "replace")

        if not self.PORT:
            raise ValueError("Serial port is empty in config.ini.")

        self.serialConnection = serial.Serial()
        self.serialConnection.port = self.PORT
        self.serialConnection.baudrate = self.BAUD
        self.serialConnection.bytesize = self.BITE_SIZE
        self.serialConnection.parity = self.PARITY
        self.serialConnection.stopbits = self.STOP_BITS
        self.serialConnection.timeout = self.TIMEOUT
        self.serialConnection.xonxoff = self.XON_XOFF
        self.serialConnection.rtscts = self.RTSCTS
        self.serialConnection.write_timeout = 3

        if not self.testSerialComms():
            raise RuntimeError(
                f"Could not establish serial communication on {self.PORT}. "
                "Check that the device is connected, the COM port is correct, "
                "and no other program is using the port."
            )

        self.progress = 0

    def open_serial(self):
        try:
            if not self.serialConnection.is_open:
                self.serialConnection.open()
            return True
        except serial.SerialException as ex:
            print("Serial port could not be opened.")
            print(f"Port: {self.PORT}")
            print(f"Baud: {self.BAUD}")
            print(f"Error: {ex}")
            return False
        except OSError as ex:
            print("Operating system error while opening the serial port.")
            print(f"Port: {self.PORT}")
            print(f"Error: {ex}")
            return False

    def close_serial(self):
        try:
            if self.serialConnection.is_open:
                self.serialConnection.close()
        except serial.SerialException as ex:
            print(f"Serial port could not be closed cleanly: {ex}")

    def testSerialComms(self):
        try:
            if not self.open_serial():
                return False

            self.close_serial()

            if not self.dewk_init():
                print("comm_error")
                return False

            return True
        except serial.SerialException as e:
            print("Serial communications cannot be properly established.")
            print(e)
            self.close_serial()
            return False

    def say(self, msg=""):
        try:
            if not self.open_serial():
                return False

            self.serialConnection.write(msg.encode(self.encodingType, errors=self.encodingError))
            return True
        except serial.SerialException as ex:
            print(f"Exception occurred during say(): {ex}")
            return False
        finally:
            self.close_serial()

    def listen(self, bytesToRead=1, return_bytes=False):
        try:
            if not self.open_serial():
                return None

            msg = self.serialConnection.read(size=bytesToRead)

            if return_bytes is True:
                return msg

            return msg.decode(self.encodingType, errors=self.encodingError)
        except serial.SerialException as ex:
            print(f"Exception occurred during listen(): {ex}")
            return None

    def listen_until(self, expecting=b"\r", bytesToRead=None, return_bytes=False):
        try:
            if not self.open_serial():
                return None

            msg = self.serialConnection.read_until(expected=expecting, size=bytesToRead)
            print(msg)

            if return_bytes is True:
                return msg

            return msg.decode(self.encodingType, errors=self.encodingError)
        except serial.SerialException as ex:
            print(f"Exception occurred during listen_until(): {ex}")
            return None

    def dewk_init(self):
        if not self.say("INIT:CONT?\r\n"):
            print("Failed to send init command.")
            return False

        r = self.listen(1)

        if r == "1":
            print(f"good init is {r}")
            return True

        print(f"bad init is {r}")
        return False

    def open_data_range(self, datarange):
        self.say(f"DATA:RECORD:OPEN {datarange}\r\n")

    def leftToRead(self):
        self.say("DATA:RECORD:OPEN?\r\n")

        timeout_at = datetime.now() + timedelta(seconds=3)

        while True:
            answer = self.listen_until(return_bytes=True)
            print(answer)

            if answer is None:
                print("No response while checking opened data.")
            elif len(answer) == 0:
                print("NO DATA WAS OPENED")
            else:
                return int(answer)

            if datetime.now() >= timeout_at:
                print("leftToRead() timed out.")
                return None

    def captureBlockSize(self):
        blockSize = self.listen_until(expecting=b",", return_bytes=True)

        if not blockSize:
            raise RuntimeError("Could not read block size from device.")

        return int(blockSize[:-1])

    def removeheader(self):
        header = self.listen(bytesToRead=3, return_bytes=True)
        return header

    def nextBlock(self):
        self.say("DATA:RECORD:READ?\r\n")

    def readBlock(self, blockSize=256):
        data = self.listen(blockSize, return_bytes=True)
        return data

    def progress_counter(self, tot, curpos):
        try:
            pp = curpos / tot * 100
            print(f"progress: {pp}%")
            return pp
        except ZeroDivisionError:
            print("ERROR progress: total is zero")
            return None

    def testdumpbar(self):
        self.start_sig.emit()
        completion = 0

        while completion <= 100:
            completion += 5
            self.progress_sig.emit(completion)
            sleep(0.1)

        self.finish_sig.emit()

    def dumpDewk(self, datarange):
        self.open_data_range(datarange)

        tot_to_read = self.leftToRead()

        if tot_to_read is None:
            print("No data size was returned from the device.")
            return None

        tot_blocks = math.ceil(tot_to_read / 256)

        filename = f'{datetime.now().strftime("%y%j%H%M%S")}.loo'

        with open(filename, "bw") as dumpfile:
            for block in range(tot_blocks):
                self.nextBlock()

                size = self.captureBlockSize()
                header = self.removeheader()
                data_block = self.readBlock(size)

                if data_block is not None:
                    dumpfile.write(data_block)

        return filename


class NoQuery(QObject):
    start_sig = pyqtSignal()
    progress_sig = pyqtSignal(int)
    finish_sig = pyqtSignal()

    @pyqtSlot()
    def run(self):
        self.start_sig.emit()
        completion = 0

        while completion <= 100:
            print(completion, " c")
            completion += 5
            self.progress_sig.emit(completion)
            sleep(0.1)

        self.finish_sig.emit()


if __name__ == "__main__":
    try:
        q = Query()
    except Exception as ex:
        print("Failed to initialize Query.")
        print(ex)
    else:
        input(">>> ")
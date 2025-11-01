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

    
    
# # # # # # # # # ## ##  # # # 
programExit = False
# # # Opening Serial Ports # # #

class Query:
    def __init__(self):
        #self.query_return = pyqtSignal(bool)
        self.connectedSuccessfully = False
        SelectedSettings = 'default'
        # # # Reading Configs # # #
        self.config = configparser.ConfigParser()
        self.config.read("config.ini")
        # Setting configuration values
        self.PORT = self.config[SelectedSettings]['port']
        self.BAUD = self.config[SelectedSettings]['baud']
        self.PARITY = self.config[SelectedSettings]['parity']
        self.BITE_SIZE = self.config[SelectedSettings]['biteSize']
        self.STOP_BITS = self.config[SelectedSettings]['stopBits']
        self.TIMEOUT = self.config[SelectedSettings]['timeOut']
        self.XON_XOFF = self.config[SelectedSettings]['xOnOff']
        self.RTSCTS = self.config[SelectedSettings]['rtscts']
        # Data settings
        self.encodingType = self.config[SelectedSettings]['type']
        self.encodingError = self.config[SelectedSettings]['error']
        ## Might remove the below if statement and add it to each function that requires
        ## to open the connection so the connection can stay closed by default
        #self.serialConnection = serial.Serial('COM8')
        self.serialConnection = serial.Serial(
            self.PORT,
            self.BAUD,
            bytesize=int(self.BITE_SIZE),
            parity=self.PARITY,
            stopbits=int(self.STOP_BITS),
            timeout=float(self.TIMEOUT)
        )
            # , xonxoff=bool(self.XON_XOFF)
            # , rtscts=bool(self.RTSCTS)
            # , write_timeout=3
        # )
        
        # self.serialConnection.port = self.PORT
        # self.serialConnection.baudrate = self.BAUD
        # self.serialConnection.bytesize = serial.EIGHTBITS
        # self.serialConnection.parity = serial.PARITY_NONE
        # self.serialConnection.stopbits = serial.STOPBITS_ONE
        
        if not self.testSerialComms():
            exit()
        
        self.progress = 0
    
    def testSerialComms(self):
        try:
            if self.serialConnection.is_open:
                print('Seria comms where already open.')
                self.serialConnection.close()
                self.serialConnection.open()
                self.serialConnection.close()
                if not self.dewk_init():
                    print('comm_error')
                    exit()
            else:
                self.serialConnection.open()
                self.serialConnection.close()
                if not self.dewk_init():
                    print('comm_error')
                    exit()
            return True
        except serial.SerialException as e:
            print('Serial communications can\'t be properly established.')
            print(e)
            return False
            
            
    def say(self,msg=''):
        try:
            if not self.serialConnection.is_open:
                self.serialConnection.open()
            self.serialConnection.write(msg.encode())
            self.serialConnection.close()
            return True
        except:
            if self.serialConnection.is_open:
                self.serialConnection.close()
            return False
            
    def listen(self, bytesToRead=1, return_bytes=False):
        try:
            if not self.serialConnection.is_open:
                self.serialConnection.open()
            msg = self.serialConnection.read(size=bytesToRead)
            #self.serialConnection.close()
            if return_bytes is True:
                return msg
            else:
                return msg.decode()
        except serial.SerialException as ex:
            print(f'Exception occurred during listen() MORE INFO : {ex}')
            if self.serialConnection.is_open:
                self.serialConnection.close()
            return None
        
    def listen_until(self, expecting= b'\r', bytesToRead= None, return_bytes=False):
        #try:
        if not self.serialConnection.is_open:
            self.serialConnection.open()
        msg = self.serialConnection.read_until(expected=expecting, size=bytesToRead)
        #self.serialConnection.close()
        print(msg)
        if return_bytes is True:
            return msg
        else:
            return msg.decode()
    
    def dewk_init(self):
        self.say('INIT:CONT?\r\n')
        r = self.listen(1)
        if r == '1':
            print(f'good init is {r}')
            
            return True
        else:
            print(f'bad init is {r}')
            
            return False
        
        return r
        ##########################################################################
    def open_data_range(self, datarange):
        # datarange format "yyyy,mm,dd,hh,mm,ss,yyyy,mm,dd,hh,mm,ss"
        self.say(f"DATA:RECORD:OPEN {datarange}\r\n")
        
    def leftToRead(self):
        self.say('DATA:RECORD:OPEN?\r\n')
        #answer = self.listen_until(expecting='\r')
        tNow = datetime.now()
        t30sLater  = timedelta(seconds=3)+tNow
        while True: ############ TODO PROPER ERROR HANDLING
            answer = self.listen_until( return_bytes= True)#expecting= '\r',
            print(answer)# = int(answer)
            if len(answer) == 0:
                print('NO DATA WAS OPENED')
            else:
                return int(answer)
                
            if datetime.now() >= t30sLater:
                print('leftToRead() timed out, exceptional.')
                exit() 
                break
            
    ## HOW MUCH DATA
    
    ########   STEP  ONE
    def captureBlockSize(self):
        blockSize = self.listen_until(expecting= b',', return_bytes= True)
        blockSize = int(blockSize[:-1])
        return blockSize
        
    #########      STEP    TWO
    def removeheader(self):
        header = self.listen(bytesToRead=3, return_bytes=True)
        return header
    
    def nextBlock(self):
        self.say("DATA:RECORD:READ?\r\n")
    
    #########      STEP    THREE   
    ## read block of data
    def readBlock(self, blockSize=256):
        dada = self.listen(blockSize, return_bytes=True)
        
        return dada
    ##########              DUMP                   #########            #############     ########
    
    def progress_counter(self, tot, curpos):
        
        try:
            pp = curpos/tot*100
            print(f"progress: {pp}%")
            
            return pp
        except:
            print("ERROR progress")
            pass
            
    def testdumpbar(self):
        self.start_sig.emit()
        completion = 0
        while completion <= 100:
            completion += 5
            #self.progress_sig.setValue(completion)
            self.progress_sig.emit(completion)
            sleep(0.1)
            #QTimer.singleShot(2000, Qt.TimerType.VeryCoarseTimer, lambda: self.btn.setDisabled(False))
        self.finish_sig.emit()
        
    def dumpDewk(self, datarange):
        # progress_percent = pyqtSignal(int) # later figure out this aint it
        # dumpfilename = pyqtSignal(str) # later figure out this aint it
        # if eval(self.dewk_init()) != 1:
            # return None
        # Ask dewk to open data in date range
        self.open_data_range(datarange) #"2023,5,1,0,0,0,2023,5,29,0,0,0"
        # Ask dewk the total size of message and it returns int representing bytes quantity
        tot_to_read = self.leftToRead()
        # calculate the number of repetitions required to read all blocks
        # each block is maximum 256 + 7 bytes in size 
        # the first 5 to 7 bytes carry the block size (last block will most likely not be 256bytes)
        # and the string " #11 "  for some reason idk ask some ancient wise Hart Scientific engineers (FLuke)
        if not tot_to_read == None: #TODO proper error handling maybe? who cares?
            tot_blocks = math.ceil(tot_to_read/256)
        else:
            print('fousur')
            exit()
        
        # Creates a file with .loo extension that will serve as a place to shit all these bytes into
        filename = f'{datetime.now().strftime("%y%j%H%M%S")}.loo'
        # Open the file .loo and begin dumping by iterating for each block calculated 
        with open(filename, 'bw') as dumpfile:
            for block in range(tot_blocks):
                # Ask dewk to send one block of data
                # for each repetition of this command dewk will spit out the subsequent block
                self.nextBlock()
                # Reads and returns in int digits at beginning of message before the comma in the header representing the block byte amount
                size = self.captureBlockSize()
                
                # Reads the rest of the block's header #11 so that it doesn't ruin the data
                header = self.removeheader()
                # Read up to whatever the block size captureBlockSize() found
                data_block = self.readBlock(size)
                
                # writes data block into file as BYTES
                if data_block is not None:
                    dumpfile.write(data_block)
                # for block repeats until all blocks are written
        # Return name of file where data was dumped
        #dumpfilename.emit(filename)
        return filename
        
    
    
## TODO fir test of progress bar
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
            #self.progress_sig.setValue(completion)
            self.progress_sig.emit(completion)
            sleep(0.1)
            #QTimer.singleShot(2000, Qt.TimerType.VeryCoarseTimer, lambda: self.btn.setDisabled(False))
        self.finish_sig.emit()
        
        
        
if __name__ == '__main__':
    
    q=Query()
    
    fn = q.dumpDewk("2024,10,19,0,0,0,2025,10,19,0,0,0")
    print(fn)
    
    
    # q.open_data_range("2024,10,19,0,0,0,2025,10,19,0,0,0")
    # q.say('DATA:RECORD:OPEN?\r\n')
    # rec = q.listen()
    # print(rec)
    input('>>> ')
    
    
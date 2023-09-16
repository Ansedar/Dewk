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
        query_return = pyqtSignal(bool)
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
        try:
            r=True
            self.ser = serial.Serial(self.PORT, self.BAUD, bytesize=int(self.BITE_SIZE), parity=self.PARITY, stopbits=int(self.STOP_BITS), timeout=int(self.TIMEOUT), xonxoff=int(self.XON_XOFF), rtscts=int(self.RTSCTS), write_timeout=3)
            query_return.emit(r)
        except:
            r=False
            query_return.emit(r)
        # Returns
        self.progress = None
    
    def tell(self,msg):
        self.ser.write(msg.encode())
        pass
        
    def dewk_init(self):
        try:
            self.ser.write('INIT:CONT?\n'.encode())
        except:
            return 0
        r = self.ser.read(1)
        if r == None:
            print('none')
            return 1
        print(r.decode())
        return r.decode()
        ##########################################################################
    def open_data_range(self, datarange):
        # datarange format "yyyy,mm,dd,hh,mm,ss,yyyy,mm,dd,hh,mm,ss"
        self.ser.write(f"DATA:RECORD:OPEN {datarange}\n".encode())
        
    def leftToRead(self):
        self.ser.write('DATA:RECORD:OPEN?\n'.encode())
        return self.ser.read_until().decode()
    ## HOW MUCH DATA
    
    ########   STEP  ONE
    def captureBlockSize(self):
        blockSize = self.ser.read_until(b',')


        #print('blksize')
        #print(blockSize)
        # if type(blockSize) is type(123):
            # return blockSize
        # elif type(blockSize) is type('147'):
            # return eval(blockSize)
        # elif type(blockSize) is type(b'\x32\x35\x36'): 
            # return eval(blockSize.decode())
        # else:
            # print('error')
        blockSize = eval(blockSize[:-1])
        #print(type(blockSize))
        #return blockSize.decode() blocksize
        if blockSize == None:
            print("74 is none")
            return 0
        if type(blockSize) != type(0):
            print("76 is nan")
            return 0
        return blockSize
        
    #########      STEP    TWO
    def removeheader(self):
        header = self.ser.read(3)
        #print("header ", header)
    
    def nextBlock(self):
        #print('next block')
        self.ser.write("DATA:RECORD:READ?\n".encode())
    
    #########      STEP    THREE   
    ## read block of data
    def readBlock(self, blockSize=256):
        dada = self.ser.read(blockSize)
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
        progress_percent = pyqtSignal(int)
        dumpfilename = pyqtSignal(string)
        # if eval(self.dewk_init()) != 1:
            # return None
        # Ask dewk to open data in date range
        self.open_data_range(datarange) #"2023,5,1,0,0,0,2023,5,29,0,0,0"
        tot_to_read = eval(f"{self.leftToRead()}")
        #print(str(tot_to_read))
        # calculate the number of repetitions required to read all blocks, if all block were the same size
        tot_blocks = math.ceil(tot_to_read/256)
        #print(str( tot_blocks))
        # the last block is the only block with different size, calculates its size
        # last_block_size = tot_to_read%256 # not used because reading size directly from block headder works
        #print(str(last_block_size))
        
        filename = f'{datetime.now().strftime("%-y%j%H%M%S")}-dumpfile.loo'
        with open(filename, 'bw') as dumpfile:
            # for everybyte in dumpliner:
                # dumpfile.write(everybyte)
            for block in range(tot_blocks):
                try:
                    self.progress = self.progress_counter(tot_blocks, block)
                    progress_percent.emit(int(self.progress))
                except:
                    print("query dumpdewk progress_percent rror.")
                # ask dewk to write a block of data
                self.nextBlock()
                # print("blk: ", block)
                # Read digits at beginning of message before a comma representing block size in bytes
                size = self.captureBlockSize()
                # print("109: ", size)
                # Read the rest of the block's header #11
                self.removeheader()
                # Read up to data size
                data_block = self.readBlock(size)
                # print(data_block)
                # writes data block into file as bytes
                dumpfile.write(data_block)
                # for block repeats until all blocks are written
        # Return name of file where data was dumped
        dumpfilename.emit(filename)
        return filename
        
    
    # def read_x_bytes(total_byte_amount):
        # byteRead=0
        # while byteRead <= total_byte_amount:
            # if total_byte_amount-byteRead <= 256:
            
        
    
    # def readRawData(self, method=1):
        # dada = self.ser.readline()
        # #print("JK: ", dada)
        # pack = []
        # n11 = False
        # for line in dada:
            # # print(line)
            # # print('\n')
            # iteration = 0
            # for e in line:
                
                # if (chr(e) != "," and not n11):
                    # pack.append(chr(e))
                    # iteration += 1
                # elif (chr(e) == ',' and not n11):
                    # packsize = int(''.join(pack))
                    # #packsize = int(packsize.strip())
                    # pack=[]
                    # iteration += 1
                    # n11 = True
                # elif(iteration<len(str(packsize))+4): ##skips "#11"
                    # iteration += 1
                # elif(iteration>=len(str(packsize))+4):
                    # pack.append(e)
        # return pack

    # def readNBytes( self, thismanybytes):
        # readbytes = self.ser.read()
        # return readNBytes
## TODO fir test of progress bar
class NoQuery(QObject):
    start_sig = pyqtSignal()
    progress_sig = pyqtSignal(int)
    finish_sig = pyqtSignal()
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
    
    fn = q.dumpDewk(input("{yyyy,mm,dd,hh,mm,ss}x2:>"))
    print(fn)
        # try:
            # print('blksz ', eval(q.captureBlockSize()))
        # except:
            # print('exce ', q.captureBlockSize())
        # q.readBlock();
        
        # dd = q.readRawData()
        # for d in dd:
            # print(d)
    input('>>> ')
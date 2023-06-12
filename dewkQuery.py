# Comm
import configparser
import serial
import math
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
        self.ser = serial.Serial(self.PORT, self.BAUD, bytesize=int(self.BITE_SIZE), parity=self.PARITY, stopbits=int(self.STOP_BITS), timeout=int(self.TIMEOUT), xonxoff=int(self.XON_XOFF), rtscts=int(self.RTSCTS), write_timeout=3)
    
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
        ## datarange format "yyyy,mm,dd,hh,mm,ss,yyyy,mm,dd,hh,mm,ss"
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
    def dumpDewk(self, datarange):
        # if eval(self.dewk_init()) != 1:
            # return None

        self.open_data_range(datarange) #"2023,5,1,0,0,0,2023,5,29,0,0,0"
        tot_to_read = eval(f"{self.leftToRead()}")
        #print(str(tot_to_read))
        tot_blocks = math.ceil(tot_to_read/256)
        #print(str( tot_blocks))
        last_block_size = tot_to_read%256
        #print(str(last_block_size))
        
        filename = f'{datetime.now().strftime("%Y%j")}-dumpfile.loo'
        with open(filename, 'bw') as dumpfile:
            # for everybyte in dumpliner:
                # dumpfile.write(everybyte)
            for block in range(tot_blocks):
                self.nextBlock()
                # print("blk: ", block)
                size = self.captureBlockSize()
                # print("109: ", size)
                self.removeheader()
                data_block = self.readBlock(size)
                # print(data_block)
                dumpfile.write(data_block)
                
        return filename
        
    
    # def read_x_bytes(total_byte_amount):
        # byteRead=0
        # while byteRead <= total_byte_amount:
            # if total_byte_amount-byteRead <= 256:
            
        
    
    def readRawData(self, method=1):
        dada = self.ser.readline()
        #print("JK: ", dada)
        pack = []
        n11 = False
        for line in dada:
            # print(line)
            # print('\n')
            iteration = 0
            for e in line:
                
                if (chr(e) != "," and not n11):
                    pack.append(chr(e))
                    iteration += 1
                elif (chr(e) == ',' and not n11):
                    packsize = int(''.join(pack))
                    #packsize = int(packsize.strip())
                    pack=[]
                    iteration += 1
                    n11 = True
                elif(iteration<len(str(packsize))+4): ##skips "#11"
                    iteration += 1
                elif(iteration>=len(str(packsize))+4):
                    pack.append(e)
        return pack

    # def readNBytes( self, thismanybytes):
        # readbytes = self.ser.read()
        # return readNBytes
        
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
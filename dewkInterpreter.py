from PyQt6.QtCore import QDateTime
from dewkdb import DewkDB
    # #lineBytes=np.array(['0','1'])
    # byteList=[]
    # ## Open RecordFilename as record 'r'ead 'b'ytes  // try // open().splitlines() // [line.rstrip('\n') for line in file] // for no newline
      # ## Scan line Zero
         # ## Creates an array the size of the current line
            # ## for each byte in line 
                # ## insert byte at nthbyte position of array
    # with open(RecordFilename, 'rb') as record: 
        # for line in record:
            # for byte in line:
                # byteList.append(byte)
        # if byteList[0] == b'\x80':
            # print('log format version: ', byteList[1])
           # ## if r == b"x\80" or step > 0: #80 is header
    # #print(lineBytes[:])
    # #userInput = input().lower()


## todo

## get bytes into a list/array to select and identify it's position and calculate other values accordingly


## get data From file
##    - doesn't have #11 header 
##    - comes whole not in blocks
## get data from source
##    - comes in 256 b blocks
##    - haz #11 header
## put data on file
## convert data from bin to text 
## convert data from text to bin


class Interpreter:
    def __init__(self, data):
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

        self.B_ONE_SEC = b'\x00'
        self.B_TWO_SEC = b'\x01'
        self.B_FIVE_SEC = b'\x02'
        self.B_TEN_SEC = b'\x03'
        self.B_FIFTEEN_SEC = b'\x04'
        self.B_THRTY_SEC = b'\x05'
        self.B_ONE_MIN = b'\x06'
        self.B_TWO_MIN = b'\x07'
        self.B_FIVE_MIN = b'\x08'
        self.B_TEN_MIN = b'\x09'
        self.B_FIFTEEN_MIN = b'\x0A'
        self.B_TWENTY_MIN = b'\x0B'
        self.B_THRTY_MIN = b'\x0C'
        self.B_ONE_HOUR = b'\x0D'
        self.TIME_INTERVAL_LIST = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1200, 1800, 3600]
        
# other init
        self.openFile = open(data, "br")
        #self.openFileChecksum = open(data, "br")
        self.CHECKSUM_ZERO = '0000'
        self.start_datetime = False
        self.collected_data = [[],[]]
        #self.intd_data_dics_block_list = []
        self.ir=[0]*2
        
        
# End init


    def interpret_header(self): #Returns Instructions
        
        instructions = dict(header=b'',
                            recopt=b'',
                            alarms=b'',
                            dattim=QDateTime(),
                            interv=0,
                            resolu=0,
                            intres=b'',
                            senone=['']*3,
                            sentwo=['']*3,
                            instru=['']*3)
        
        while True:
            code = self.openFile.read(1)
            match code:
                case self.START_HEADER:
                    instructions['header'] = self.header_start()
                    continue
                case self.RECORDING_OPTION:
                    instructions['recopt'] = self.recording_option()
                    continue
                case self.ALARM_SETTINGS:
                    instructions['alarms'] = self.alarm_settings()
                    continue
                case self.DATE_TIME:
                    dt = self.date_time()
                    instructions['dattim'] = QDateTime(dt['year'],dt['month'],dt['day'],dt['hour'],dt['minute'],dt['second'])
                    # print(instructions['dattim'].date().toString('"datetime: "yy-M-d'), instructions['dattim'].time().toString('hhmm'))
                    continue
                case self.INTERVAL_RESOLUTION:
                    ir = self.interval_resolution()
                    instructions['interv'] = self.TIME_INTERVAL_LIST[ir[0]]
                    instructions['resolu'] = ir[1]
                    continue
                case self.SENSOR_1_ID:
                    instructions['senone'] = self.three_strings()
                    continue
                case self.SENSOR_2_ID:
                    instructions['sentwo'] = self.three_strings()
                    continue
                case self.RESERVED_1:
                    # print(RESERVED_1,"RESERVED_1",RESERVED_1,RESERVED_1)
                    continue
                case self.RESERVED_2:
                    # print(RESERVED_2,RESERVED_2,"RESERVED_2",RESERVED_2)
                    continue
                case self.INSTRUMENT_ID:
                    instructions['instru'] = self.three_strings()
                    continue
                case self.END_HEADER:
                    #print('End Header')
                    # # # # # # # # # # # # # START OF DATA COLLECTION (8F)  # # # # # # # # # # # # 
                    #self.collect_measured_data()
                    # # # # # # # # # # # # # END OF DATA COLLECTION (8F)  # # # # # # # # # # # # 
                    #self.DataInterpreter(dt, recopt, ir)
                    return instructions

                case self.CHECKSUM: 
                    # # # # # # # # # # # # # ENF OF FILE  # # # # # # # # # # # #      EOF
                    # print("############EOF################")
                    self.openFile.read(1)
                    self.openFile.read(1)
                    break
                case _:
                    break
        return instructions
        
        
#collect_measured_data returns [temp,hum,rec_len] from interpret_header / temp and hum readings 
##for the total record length
    def collect_measured_data(self, instructions): 

        ch1_bt = None
        ch1_bh = None
        ch2_bt = None
        ch2_bh = None

        turn = True
        temp = []
        hum = []
        rec_len = 0
        #calculates decimal places for t temperature and h humidity from instruction['resolu'] hexadecimal data
        dec_places_t = eval('0.'+'0'*(int(instructions['resolu'].to_bytes(1,'big').hex()[1])-1)+'1')
        n_dec_places_t = int(instructions['resolu'].to_bytes(1,'big').hex()[1])
        dec_places_h = eval('0.'+'0'*(int(instructions['resolu'].to_bytes(1,'big').hex()[0])-1)+'1')
        n_dec_places_h =  int(instructions['resolu'].to_bytes(1,'big').hex()[0])
        #print("DECIMAL PLACE H ",dec_places_h)
        #dddd = 0
        while True:
            read_byte = self.openFile.read(1)
            match read_byte:
                case self.START_HEADER:
                    hs = self.header_start() ## reads one byte
                    print('New Header ...', hs)
                    break
                case self.CH1_BASE_TEMP:
                    ch1_bt = self.base() ## reads two bytes
                    # print('ch1_bt: ', ch1_bt)
                    # print(ch1_bt)
                    continue
                case self.CH1_BASE_HUM:
                    ch1_bh = self.base() ## reads two bytes
                    #rint('ch1_bh: ', ch1_bh)
                    # print(ch1_bh)
                    continue
                case self.CH2_BASE_TEMP:
                    ch2_bt = self.base() ## reads two bytes
                    # print('ch2_bt: ', ch2_bt)
                    
                    continue
                case self.CH2_BASE_HUM:
                    ch2_bh = self.base() ## reads two bytes
                    # print('ch2_bh: ', ch2_bh)
                    continue
                case self.CHECKSUM: 
                    # # # # # # # # # # # # # ENF OF FILE  # # # # # # # # # # # #      EOF
                    # print("############EOF################")
                    self.openFile.read(1)
                    self.openFile.read(1)
                    break
                case self.EOF:
                    print('dewkInterpreter.py - collect_measured_data: EOF reached and no checksum or othe end found file might be corrupted or not it')
                    break
                case _:
                    # resolution hex val [0] is for hum dec places, reslution hex val [1] is for temperature 
                    # Ok seriously though I don't remembe wtf is going on here whats the difference between dec_places and n_dec_places
                    if ch1_bt is None and ch1_bh is None and ch2_bt is  None and ch2_bh is None:
                        print("No base found, dewkInterpreter Collect measured data")
                        pass
                    if turn:
                        #print('ch1_bt: ', ch1_bt) th fuck
                        print(rec_len)
                        rec_len += 1
                        new_temp=ch1_bt + dec_places_t*self.tci(int.from_bytes(read_byte, 'big'))
                        #either way this will append all the temperature values into temp for this group of readings same at the bottom for humidity
                        temp.append(round(new_temp, n_dec_places_t ))
                        #print(round(self.CelsiusToFaren(ch1_bt), int(instructions['resolu'].to_bytes(1,'big').hex()[1]) ),",",read_byte.hex(),",")
                        turn = False
                        
                    else:
                       
                        #dddd += dec_places_h*twoscompvalh
                        #print("dddd: ",dddd)
                        #print(twoscompvalh)
                        new_hum = ch1_bh + dec_places_h*self.tci(int.from_bytes(read_byte, 'big'))
                        #print("CH1_bh: ", ch1_bh)
                        hum.append(round(new_hum, n_dec_places_h ))
                        #print(twoscompvalh, ' -- ', read_byte, ' :: ', ch1_bh)
                        turn = True
                    continue
        ## Barely any clue on how this all works but this returns temp and hum readings for the total duration of the record length 
        return [temp,hum,rec_len]

    def DataInterpreter(self):
        instructions = []
        intd_data_dics_block_list = []
        while True:
             ## Header gives instructions to interpret data properly interpret_header 
             ## Sorts the instrutions into a dictionary
            instructions = self.interpret_header()
            if instructions is None:
                print("no instructions")
                break
            date_start = instructions['dattim']
            ## collect_measured_data takes the infromation from the instruction dictionary and calculates temp,hum and record length
            data = self.collect_measured_data(instructions) ## Data is collected using collect_measured_data()
                
            if data[0] == [] or data[1] == [] or data[2] == 0:
                print(data)
                print("no more d, interpreter 249")
                break
            day = date_start.date()
            time = date_start.time()
            d_time = time.second()
            #print(instructions['alarms'])
            
            # ########################### KEEP ####################################
            ## [temp, hum, rec_len]  
            for d in range(data[2]):
                # print(day.toString("yyMMdd "), time.addSecs(d_time).toString("hhmm "), "t: ", data[0][d], "h: ", data[1][d])
                # #600:  self.TIME_INTERVAL_LIST[self.ir[0]]
                # d_time+=instructions['interv']
            # ########################### KEEP ####################################
                fdata = {
                    'IMod':instructions['instru'][0],#.decode(),
                    'ISN':instructions['instru'][1],#.decode(),
                    'IVer':instructions['instru'][2],#.decode(),
                    'Mod1':instructions['senone'][0],#.decode(),
                    'SN1':instructions['senone'][1],#.decode(),
                    'ID1':instructions['senone'][2],#.decode(),
                    'Mod2':instructions['sentwo'][0],#.decode(),
                    'SN2':instructions['sentwo'][1],#.decode(),
                    'ID2':instructions['sentwo'][2],#.decode(),
                    'Date':instructions['dattim'].date().toString('yyyy-MM-dd'),
                    'Time':instructions['dattim'].time().addSecs(d_time).toString('hhmm'),
                    'S1Temp':data[0][d],
                    'S1Humi':data[1][d],
                    'S2Temp':0,
                    'S2Humi':0,
                    'RecOpt':instructions['recopt'].hex(),
                    'Alarms':instructions['alarms'].hex()
                }
                
                intd_data_dics_block_list.append(fdata) ######### last poijn
                d_time+=instructions['interv']
        return intd_data_dics_block_list
            
    def DataInterpreter_to_db(self, dbname=None):
        instructions = [0]
        if dbname == None:
            db = DewkDB()
        else:
            db = DewkDB(dbname)
        while True:
            instructions = self.interpret_header()
            if instructions == None:
                break
            date_start = instructions['dattim']
            data = self.collect_measured_data(instructions)
            if data == None:
                print('data brokn')
                break
            if data[0] == [] or data[1] == [] or data[2] == 0:
                print("no more d,  Interpreter  265")
                break
            day = date_start.date()
            time = date_start.time()
            d_time = time.second()
            
            for d in range(data[2]):
                fdata = {
                    'IMod':instructions['instru'][0].decode(),
                    'ISN':instructions['instru'][1].decode(),
                    'IVer':instructions['instru'][2].decode(),
                    'Mod1':instructions['senone'][0].decode(),
                    'SN1':instructions['senone'][1].decode(),
                    'ID1':instructions['senone'][2].decode(),
                    'Mod2':instructions['sentwo'][0].decode(),
                    'SN2':instructions['sentwo'][1].decode(),
                    'ID2':instructions['sentwo'][2].decode(),
                    'Date':instructions['dattim'].date().toString('yyyy-MM-dd'),
                    'Time':instructions['dattim'].time().addSecs(d_time).toString('hhmm'),
                    'S1Temp':data[0][d],
                    'S1Humi':data[1][d],
                    'S2Temp':0,
                    'S2Humi':0,
                    'RecOpt':instructions['recopt'].decode(),
                    'Alarms':instructions['alarms'].hex()
                }
                db.insert(fdata)
                d_time+=instructions['interv']
        # print('t datetime: ', self.start_datetime.date().toString("yyyy, M ,d "))
        # for n in range(len(self.collected_data[0])):
            # print('time: ', instructions['dattim'].time().toString("hhmm"), 't: ', self.collected_data[0][n], 'h: ', self.collected_data[1][n])
            # #600:  self.TIME_INTERVAL_LIST[self.ir[0]]
            # self.start_datetime.time().addSecs(600)
# date_time 
    def DataInterpreter_multiple_db(self):
        instructions = [0]
        if dbname == None:
            db = DewkDB()
        else:
            db = DewkDB(dbname)
        while True:
            instructions = self.interpret_header()
            if instructions == None:
                break
            date_start = instructions['dattim']
            data_th = self.collect_data_th(instructions)
            if data_th == None:
                print('data_th brokn')
                break
            if data_th[0] == [] or data_th[1] == [] or data_th[2] == 0:
                print("no more d,  Interpreter  337")
                break
            day = date_start.date()
            time = date_start.time()
            d_time = time.second()
            
            for d in range(data_th[2]):
                fdata_th = {
                    'IMod':instructions['instru'][0].decode(),
                    'ISN':instructions['instru'][1].decode(),
                    'IVer':instructions['instru'][2].decode(),
                    'Mod1':instructions['senone'][0].decode(),
                    'SN1':instructions['senone'][1].decode(),
                    'ID1':instructions['senone'][2].decode(),
                    'Mod2':instructions['sentwo'][0].decode(),
                    'SN2':instructions['sentwo'][1].decode(),
                    'ID2':instructions['sentwo'][2].decode(),
                    'Date':instructions['dattim'].date().toString('yyyy-MM-dd'),
                    'Time':instructions['dattim'].time().addSecs(d_time).toString('hhmm'),
                    'S1Temp':data_th[0][d],
                    'S1Humi':data_th[1][d],
                    'S2Temp':0,
                    'S2Humi':0,
                    'RecOpt':instructions['recopt'].decode(),
                    'Alarms':instructions['alarms'].hex()
                }
                db.insert(fdata_th)
                d_time+=instructions['interv']
                    
    def header_start(self):
        return self.openFile.read(1)
        
        # Opens the file and reads and returns rec opts
    def recording_option(self):
        ro = self.openFile.read(1)
        return ro
        
        # Opens the file and reads and returns base value for data interpretation
    def base(self):
        # collect base of data and returns int
        b = [b'']*2
        b[0] = int.from_bytes(self.openFile.read(1), 'big')
        b[1] = int.from_bytes(self.openFile.read(1), 'big')
        n = f'{b[0]}.{b[1]}'
        print(type(eval(n)))
        return float(n)
        
        # Opens the file and reads and returns alarm settings of dewk
    def alarm_settings(self):
        b = self.openFile.read(28)
        return b
        
        # # Opens the file and reads and returns dict of date & time
    def date_time(self):
        d_t = self.openFile.read(6)
        ymdhms={
            'year':2000,
            'month':0,
            'day':0,
            'hour':0,
            'minute':0,
            'second':0
        }
        for n, t in enumerate(ymdhms):
            ymdhms[t]+=d_t[n]
        return ymdhms
        
        # Opens the file and reads and returns the interval resolution settings of dewk
        ##  for eg. b'\x12' hum = .x temp = .xx
    def interval_resolution(self):
        self.ir = [0]*2
        self.ir[0] = int.from_bytes(self.openFile.read(1), 'big')
        self.ir[1] = int.from_bytes(self.openFile.read(1), 'big')
        # print('IR: ', self.ir)
        return self.ir
        
        # Opens the file and reads and return 3 strings 
    def three_strings(self):
        string_number = 0
        ts = [b'']*3
        while True:
            b = self.openFile.read(1)
            match b:
                case b'\x00':
                    
                    if string_number > 1:
                        break
                    #save string
                    #count time
                    
                    string_number += 1
                case _:
                    #add to string

                    ts[string_number] += b
        ## Convert bytes to string
        ts = [undecoded_bytes.decode() for undecoded_bytes in ts]

        return ts
    
    def twos_comp(hexstr):
        value = int(hexstr, 16)
        if value & (1 << (8 - 1)):
            value -= 1 << 8
        return value
    
    def tci(self,i):
        if i & (1 << (8-1)):
            i -= 1<<8
        return i
    def CelsiusToFaren(self, c):
        f = (c*9/5)+32
        return f
        
    # def checksumAdder(tba):
        # if type(tba) == type(0):
            # self.file_checksum += tba
        # elif type(tba) == type(b'b'):
            # self.file_checksum += int.from_bytes(tba)
        # else:
            # print("checksum adder type not found")
        # return self.file_checksum
    ## Merged with ChecksumOfFile()
    # def fileToBeSum_checked(self, filename):
        # with open(filename, "br") as f:
            # openFileChecksum = f.read(-1)
        # print(len(openFileChecksum), "dewkInterp read-1 filetobesumchecked")
        # return openFileChecksum
    
    def checksumOfFile(self, filename): # GOOD for checkingsum ## b
        # Hex value FFFF equals to int 65535
        HexFFFF = 65535
        
        # Get the .loo file to check if data is intact
        with open(filename, "br") as f:
            open_file_checksum = f.read(-1)
        print(len(open_file_checksum), "dewkInterp read-1 filetobesumchecked")
        
        
        databytes=open_file_checksum[:-2] # get all bytes except last two
        checksum = open_file_checksum[-2:] # get last two bytes (checksum values)
        
        # SUM of all the bytes in the file (exept checksum bytes)
        databytessum = 0
        for i in databytes:
            databytessum += i
            
         # SUM of Checksum bytes for eg if file ends aabb final number will be int of bbaa
        firstChecksumByte = checksum.hex()[:2] # Str of first 2 hex characters 
        secondChecksumByte = checksum.hex()[2:] # Str of last 2 .............
        # prefix second byte of hex to first
        secPlusFir = secondChecksumByte+firstChecksumByte # Str
        #convert the swapped hex bytes to int
        cssf = int(secPlusFir, 16) # Int
        # sum the swapped bytes int value to sum of rest of file's hex bytes 
        # then convert the sum to hex value and clip the last 4 characters
        # the sum will always end with 4 zeros if all the data is intact
        checkSumResult = hex(cssf+databytessum)[-4:]
        # print(open_file_checksum[-3:])
        # print(firstChecksumByte)
        # print(secondChecksumByte)
        # print(checkSumResult)
        if checkSumResult == self.CHECKSUM_ZERO:
            print('Checksum Good')
            return True
        else:
            print('Checksum Bad')
            return False

if __name__ == '__main__':

    #datafile = "./dumpfile.loo"
    datafile = "./25292222302.loo" # This the big one

    I = Interpreter(datafile)
    db = DewkDB()
    if I.checksumOfFile(datafile):
        print('goo')
    interpreted_data_blocks = I.DataInterpreter()
    print(interpreted_data_blocks)
    
    ## usigng I.DataInterpreter()
    # for nth in range(len(interpreted_data_blocks)):
        # for k in interpreted_data_blocks[nth].keys():
            # print("K: ", k,":::",interpreted_data_blocks[nth][k])
    # for nth in range(len(interpreted_data_blocks)):
        # for k in interpreted_data_blocks[nth].keys():
            # print("K: ", k,":::",interpreted_data_blocks[nth][k])
    # db.insert_multiple(interpreted_data_blocks)
    
    
    
    # checksum really works
    # try:
        # if I.checksumOfFile(I.fileToBeSum_checked(data)) == 0:  ## I.file to be sum-checked(filename)
            # I.DataInterpreter_to_db()
        # else:
            # print("checksum fail redownload file")
    # except:
        # print('checksum failed')
    input()

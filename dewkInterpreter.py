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
        self.file_checksum = 0
        self.start_datetime = False
        self.collected_data = [[],[]]
        #self.intd_data_dics_block_list = []
        self.ir=[0]*2
## fist def 


    def interpret_header(self):
        
        instructions = {
            'header' : '',
            'recopt' : '',
            'alarms' : '',
            'dattim' : '',
            'interv' : 0,
            'resolu' : 0,
            'intres' : '',
            'senone' : '',
            'sentwo' : '',
            'instru' : ''
        }
        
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
                    # print('End Header')
                    # # # # # # # # # # # # # START OF DATA COLLECTION (8F)  # # # # # # # # # # # # 
                    #self.collect_data()
                    # # # # # # # # # # # # # END OF DATA COLLECTION (8F)  # # # # # # # # # # # # 
                    #self.interpret_data(dt, recopt, ir)
                    return instructions
                case self.CHECKSUM: 
                    # # # # # # # # # # # # # ENF OF FILE  # # # # # # # # # # # #      EOF
                    # print("############EOF################")
                    self.openFile.read(1)
                    self.openFile.read(1)
                    break
                case _:
                    # print("DIDN'T FIND END_HEADER or CHECKSUM")
                    return None
                    break


    def collect_data(self, instructions):
        # print("collecting data dasssssssssssssssssssssssssss")
        turn = True
        temp = []
        hum = []
        rec_len = 0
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
                    hs = self.header_start()
                    # print('New Header ...', hs)
                    break
                case self.CH1_BASE_TEMP:
                    ch1_bt = self.base()
                    # print('ch1_bt: ', ch1_bt)
                    # print(ch1_bt)
                    continue
                case self.CH1_BASE_HUM:
                    ch1_bh = self.base()
                    #rint('ch1_bh: ', ch1_bh)
                    # print(ch1_bh)
                    continue
                case self.CH2_BASE_TEMP:
                    ch2_bt = self.base()
                    # print('ch2_bt: ', ch2_bt)
                    
                    continue
                case self.CH2_BASE_HUM:
                    ch2_bh = self.base()
                    # print('ch2_bh: ', ch2_bh)
                    continue
                case self.CHECKSUM: 
                    # # # # # # # # # # # # # ENF OF FILE  # # # # # # # # # # # #      EOF
                    # print("############EOF################")
                    self.openFile.read(1)
                    self.openFile.read(1)
                    return [temp,hum,rec_len]
                    break
                case _:
                    
                   # resolution hex val [0] is for hum dec places, reslution hex val [1] is for temperature 
                    if turn:
                        rec_len += 1
                        new_temp=ch1_bt + dec_places_t*self.tci(int.from_bytes(read_byte, 'big'))
                        
                        temp.append(round(new_temp, n_dec_places_t ))
                        #print(round(self.c_to_f(ch1_bt), int(instructions['resolu'].to_bytes(1,'big').hex()[1]) ),",",read_byte.hex(),",")
                        turn = False
                        
                    else:
                        twoscompvalh = self.tci(int.from_bytes(read_byte, 'big'))
                        #dddd += dec_places_h*twoscompvalh
                        #print("dddd: ",dddd)
                        #print(twoscompvalh)
                        new_hum = ch1_bh + dec_places_h*twoscompvalh
                        #print("CH1_bh: ", ch1_bh)
                        hum.append(round(new_hum, n_dec_places_h ))
                        #print(twoscompvalh, ' -- ', read_byte, ' :: ', ch1_bh)
                        turn = True
        return [temp,hum,rec_len]

    def interpret_data(self):
        instructions = []
        intd_data_dics_block_list = []
        while True:
            instructions = self.interpret_header() ## Header gives instructions to interpret data properly
            if instructions == None:
                print("no instructions")
                break
            date_start = instructions['dattim']
            data = self.collect_data(instructions) ## Data is collected using collect_data()
            if data == None:
                print('data brokn')
                break
            if data[0] == [] or data[1] == [] or data[2] == 0:
                print("no more d, Interpreter 235")
                break
            day = date_start.date()
            time = date_start.time()
            d_time = time.second()
            #print(instructions['alarms'])
            
            # ########################### KEEP ####################################
            for d in range(data[2]):
                # print(day.toString("yyMMdd "), time.addSecs(d_time).toString("hhmm "), "t: ", data[0][d], "h: ", data[1][d])
                # #600:  self.TIME_INTERVAL_LIST[self.ir[0]]
                # d_time+=instructions['interv']
            # ########################### KEEP ####################################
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
                
                intd_data_dics_block_list.append(fdata) ######### last poijn 
                d_time+=instructions['interv']
        return intd_data_dics_block_list
            
    def interpret_data_to_db(self, dbname=None):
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
            data = self.collect_data(instructions)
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
    def interpret_data_multiple_db(self):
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
    
    def recording_option(self):
        ro = self.openFile.read(1)
        return ro
    
    def base(self):
        b = [b'']*2
        b[0] = int.from_bytes(self.openFile.read(1), 'big')
        b[1] = int.from_bytes(self.openFile.read(1), 'big')
        n = f'{b[0]}.{b[1]}'
        
        return eval(n)
        
    def alarm_settings(self):
        b = self.openFile.read(28)
        return b
    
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
        ## b'\x12' hum = .x temp = .xx
    def interval_resolution(self):
        self.ir = [0]*2
        self.ir[0] = int.from_bytes(self.openFile.read(1), 'big')
        self.ir[1] = int.from_bytes(self.openFile.read(1), 'big')
        # print('IR: ', self.ir)
        return self.ir
        
    def three_strings(self):
        string_number = 0
        three_strings = [b'']*3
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

                    three_strings[string_number] +=b
        return three_strings
        # cofirms if checksums
    def checksum(self, file_checksum):
        first_byte = self.openFile.read(1)
        second_byte = self.openFile.read(1)
        ## bytes switch order
        checksumcheck = hex(file_checksum+int.from_bytes(second_byte+first_byte,'big'))[3:]
        print(file_checksum, '+', second_byte, first_byte, '=',checksumcheck)
        if checksumcheck == 0:
            return True
        else:
            return False
    def twos_comp(hexstr):
        value = int(hexstr, 16)
        if value & (1 << (8 - 1)):
            value -= 1 << 8
        return value
    
    def tci(self,i):
        if i & (1 << (8-1)):
            i -= 1<<8
        return i
    def c_to_f(self, c):
        f = (c*9/5)+32
        return f
        
    def checksumAdder(tba):
        if type(tba) == type(0):
            self.file_checksum += tba
        elif type(tba) == type(b'b'):
            self.file_checksum += int.from_bytes(tba)
        else:
            print("checksum adder type not found")
        return self.file_checksum
    
    def fileToBeSum_checked(self, filename):
        with open(filename, "br") as f:
            openFileChecksum = f.read(-1)
        # print(len(openFileChecksum), "filetobesumchecked")
        return openFileChecksum
    
    def checksumOfFile(self, open_file_checksum): # GOOD for checkingsum ## b
        # # sum = 0
        # # while True:
            # # by = b.read(1)
            # # if by == b'':
                # # try:
                    # # return int(hex(check+sum)[3:])
                # # except:
                    # # return hex(check+sum)[3:]
                # # break
            
            # # match by:
                # # case self.CHECKSUM:
                    # # sum += by[0]
                    # # sum %= 65536
                    # # b1 = b.read(1)
                    # # b2 = b.read(1)
                    # # check = int.from_bytes(b2+b1,'big')
                    # # #print(check)
                # # case _:
                    # # sum += by[0]
        # all = open_file_checksum.read(-1) # read all
        # print("open_file_checksum len:", len(open_file_checksum), open_file_checksum)
        tbc=open_file_checksum[:-2] # get all bytes except last two
        
        checksum = open_file_checksum[-2:] # get last two bytes (checksum values)
        # print("CHCKSUM: ", open_file_checksum[-2:])
        tbcsum = 0
        for i in tbc:
            tbcsum += i
        # print("cheecky::",checksum)
        check = int.from_bytes(checksum[1].to_bytes(1,'big')+checksum[0].to_bytes(1,'big'))
        # print('sum :', tbcsum%65536, ' check: ', check)#.to_bytes(1,'big').hex()
        try:
            ret = int(hex(tbcsum%65536+check)[3:])
            print("checksum return int: ", ret)
            return ret
        except:
            ret = hex(tbcsum%65536+check)[3:]
            print("checksum return hex: ", ret)
            return ret

if __name__ == '__main__':

    datafile = "./dumpfile.loo"

    I = Interpreter(datafile)
    db = DewkDB()
    
    interpreted_data_blocks = I.interpret_data()
    #print(len(interpreted_data_blocks))
    
    ## usigng I.interpret_data()
    # for nth in range(len(interpreted_data_blocks)):
        # for k in interpreted_data_blocks[nth].keys():
            # print("K: ", k,":::",interpreted_data_blocks[nth][k])
    # for nth in range(len(interpreted_data_blocks)):
        # for k in interpreted_data_blocks[nth].keys():
            # print("K: ", k,":::",interpreted_data_blocks[nth][k])
    db.insert_multiple(interpreted_data_blocks)
    
    # checksum really works
    # try:
        # if I.checksumOfFile(I.fileToBeSum_checked(data)) == 0:  ## I.file to be sum-checked(filename)
            # I.interpret_data_to_db()
        # else:
            # print("checksum fail redownload file")
    # except:
        # print('checksum failed')
    input()

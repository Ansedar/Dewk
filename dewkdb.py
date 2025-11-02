import sqlite3
import os.path as osp
from datetime import datetime
#import config ## put address to store db
dbplace = ''

sample = {
    'IMod':'1620',
    'ISN':'A4C000',
    'IVer':'0.01',
    'Mod':'2626-s',
    'SN':'A4C047',
    'ID':'ADHD',
    'Date':'2023-11-13',
    'Time':'1313',
    'S1Temp':'',
    'S1Humi':'',
    'S2Temp':'',
    'S2Humi':''
}
sample2 = {
    'IMod':'1620',
    'ISN':'A4C000',
    'IVer':'0.01',
    'Mod':'2626-s',
    'SN':'A4C047',
    'ID':'ADHD',
    'Date':'2023-11-16',
    'Time':'1313',
    'S1Temp':'',
    'S1Humi':'',
    'S2Temp':'',
    'S2Humi':''
}
## Database to store records from uncompressed data
class DewkDB:
    def __init__(self, filename='dewkDefaultDB.db'):
        self.filename=filename
        def start():
            if osp.isfile(dbplace+filename):
                print('using existing db')
                dbcon = sqlite3.connect(self.filename)
                dbcon.row_factory = sqlite3.Row
                dbcur = dbcon.cursor()
                return dbcur , dbcon
                
            else:
                print('database file exist NOT! made new one')
                dbcon = sqlite3.connect(self.filename)
                dbcon.row_factory = sqlite3.Row
                dbcur = dbcon.cursor()
                dbcur.execute('''CREATE TABLE records (IMod, ISN, IVer, Mod1, SN1, ID1, Mod2, SN2, ID2, Date, Time, S1Temp, S1Humi, S2Temp, S2Humi, RecOpt, Alarms)''')
                dbcon.commit()
                return dbcur, dbcon
        self.cur, self.con = start()
        
    def getRowContent(self,mydic):
        s=[]
        for c in mydic:
            if mydic[c] != '':
                ## SQL syntax requires string notation ' ' 
                s.append(f"'{mydic[c]}'")
        x=",".join(s)
        #print("OoOo: ",x)
        return x
    
    def getRowTitle(self,mydic):
        x=[]
        for r in list(mydic):
            if mydic[r] != '':
                x.append(f"'{r}'")
        #print(",".join(x))
        return ",".join(x)
    
    def getRowKeys(self, data):
        return data.fetchone().keys()
    def getData(self, data):
        row = data.fetchall()
        return row
    def getDataArray(self, data):
        basket = data.fetchall()
        rowc = len(basket.keys())
        
    def getRowCount(self, data):
        rows = data.fetchall()
        return len(rows)
        
    def getColCount(self,data):
        cols = data.fetchone().keys()
        return len(cols)
    
    def insert(self, data):
        # for row in data:
            # for items in row
        keys = self.getRowTitle(data)
        values = self.getRowContent(data)
        self.cur.execute(f'INSERT INTO records ({keys}) VALUES ({values})')
        
                    # 1 'IMod':instructions['instru'][0].decode(),
                    # 2 'ISN':instructions['instru'][1].decode(),
                    # 3 'IVer':instructions['instru'][2].decode(),
                    # 4 'Mod1':instructions['senone'][0].decode(),
                    # 5 'SN1':instructions['senone'][1].decode(),
                    # 6 'ID1':instructions['senone'][2].decode(),
                    # 7 'Mod2':instructions['sentwo'][0].decode(),
                    # 8 'SN2':instructions['sentwo'][1].decode(),
                    # 9 'ID2':instructions['sentwo'][2].decode(),
                    #10 'Date':instructions['dattim'].date().toString('yyyy-MM-dd'),
                    #11 'Time':instructions['dattim'].time().addSecs(d_time).toString('hhmm'),
                    #12 'S1Temp':data_th[0][d],
                    #13 'S1Humi':data_th[1][d],
                    #14 'S2Temp':0,
                    #15 'S2Humi':0,
                    #16 'RecOpt':instructions['recopt'].decode(),
                    #17 'Alarms':
                    
        self.con.commit()
        
    def insert_multiple(self, interpreted_data_blocks): #works
        #keys = []
        #values = []
        blks = []
        for block in interpreted_data_blocks:
            #print(block)
            try:
                ##keys.append(block.keys())
                ##values.append(block.values())
                blks.append(block)
            except:
                print("Got bad data block in 121 dewkdb.py")
                
        # for nth in range(len(interpreted_data_blocks)):
            # current_keys = interpreted_data_blocks[nth].keys()
            # keys.append(current_keys)
            # for k in current_keys:
                # current_values = interpreted_data_blocks[nth][k] 
            # values.append(current_values)
        #print("\n ☺☻values: \n",values)
        #print(values)
        self.cur.executemany('INSERT INTO records VALUES(:IMod,:ISN,:IVer,:Mod1,:SN1,:ID1,:Mod2,:SN2,:ID2,:Date,:Time,:S1Temp,:S1Humi,:S2Temp,:S2Humi,:RecOpt,:Alarms)', blks)
        
        
        #return {"keys":keys,"values":values}
        
    def commit_to_DB(self):
        self.con.commit()
    @staticmethod
    def todaysdate():
        return datetime.now().strftime("%Y-%m-%d")
    def getDBFromToDates(self, start, end=todaysdate()):
        return self.cur.execute(f"SELECT * FROM records WHERE date BETWEEN '{start}' AND '{end}' ORDER BY date")
    
    def datatable(self, selected_data):
        # selected_data = dbdata.con.execute(f"SELECT * FROM records WHERE date BETWEEN '2023-10-13' AND '2023-12-13' ORDER BY date")
        one_row_data = selected_data.fetchone()
        datatable = []
        while one_row_data != None:
            datatable.append(list(one_row_data[:])) # extend?
            one_row_data = selected_data.fetchone()
        return datatable


if __name__ == '__main__':
    dbdata = DewkDB()
    
    sel_dat = dbdata.getDBFromToDates('2023-05-01','2023-05-30')
    sel_data = dbdata.getRowTitle(sel_dat)
    print(dbdata.datatable(sel_data))
    # dbdata.insert(sample)
    # dbdata.insert(sample2)

    #print(dbdata.getDBFromToDates('2023-10-13','2023-12-13'))
    # data = dbdata.getDBFromToDates('2023-10-13','2023-12-13')
    # for d in data:
        # print(d[:])
        
        
   
    # datalist = [[0]*len(one_row_data.keys())]
    # for key in one_row_data.keys():
            # print(key, "\b \b\t")
    # print("\n")
    
    
    # while one_row_data != None:
        # for everykey in one_row_data.keys():
            # print(everykey, " : ", one_row_data[everykey])
        # print("\n")
        # one_row_data = selected_data.fetchone()
        
    
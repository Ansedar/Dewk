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
                return (dbcur, dbcon)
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
        
                    # data[IMod]},{
                    # data[ISN]},{
                    # data[IVer]},{
                    # data[Mod]},{
                    # data[SN]},{
                    # data[ID]},{
                    # data[Date]},{
                    # data[Time]},{
                    # data[S1Temp]},{
                    # data[S1Humi]},{
                    # data[S2Temp]},{
                    # data[S2Humi]},))
        self.con.commit()
        
    def insert_multiple(self, data): ## TODO: TEST IF THIS WORKS
        keys = []
        values = []
        for block in data:
            print(block)
            try:
                keys.append(block.keys())
                values.append(block.values())
                
            except:
                print("Got bad data block in 121 dewkdb.py")
                
        for nth in range(len(interpreted_data_blocks)):
            current_keys = interpreted_data_blocks[nth].keys()
            keys.append(current_keys)
            for k in current_keys:
                current_values.append(interpreted_data_blocks[nth][k])
            values.append(current_values)
        self.cur.executemany(f'INSERT INTO records ({keys}) VALUES ({values})')
        self.con.commit()
        
        return {"keys":keys,"values":values}
        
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
    
    sel_dat = dbdata.getDBFromToDates('2023-10-13','2023-12-13')
    print(dbdata.datatable(sel_dat))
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
        
    
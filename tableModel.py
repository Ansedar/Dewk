from PyQt6.QtCore import QAbstractTableModel, Qt
from datetime import datetime


class TableModel(QAbstractTableModel):
    def __init__(self,data):
        
        print("INIT tabel model")
        super(TableModel, self).__init__()
        self._data = data
        
    def data(self, index, role):
        print("DATA tabel model")
        if role == Qt.ItemDataRole.DisplayRole:
            value = self._data[index.row()][index.column()]
            if isinstance(value, datetime):
                return value.strftime("%Y-%m-%d")
            if isinstance(value, float):
                return "%.2f" % value
            if isinstance(value, str):
                return '"%s"' % value
            return value
	
    def rowCount(self, index):
        print("row count tabel model")
        return len(self._data)
    def columnCount(self, index):
        print("columncout tabel model")
        try:
            print("tM25: ",len(self._data[0]))
        except:
            print("No Go. date out of range no data", self._data[:])
            return 0
        return len(self._data[0])
        
    
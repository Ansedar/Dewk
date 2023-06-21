from PyQt6.QtGui import *
from PyQt6.QtWidgets import *
from PyQt6.QtCore import *
from PyQt6.QtGui import QPalette, QColor
from tableModel import TableModel
from dewkdb import DewkDB 
from datetime import datetime
from dewkQuery import Query
from dewkInterpreter import Interpreter
import sys


def qt_sql(qtDate):
    return f"{qtDate.year()}-{qtDate.month()}-{qtDate.day()}"
    

    
class MainWindow(QMainWindow):
    
    def __init__(self, *args, **kwargs):
        super(MainWindow, self).__init__(*args, **kwargs)
        #self.btn_ched = True
        self.setWindowTitle("The Dewk's Data Base Manager")
        ##      RFD
        retrieve_data_btn = QPushButton("&Retrieve from Dewk")
        retrieve_data_btn.clicked.connect(self.retrieveDataBtn)
        ##      VDB
        view_db_btn = QPushButton("View from &DB")
        view_db_btn.clicked.connect(self.viewDBBtn)
        ##         STA
        self.date_widget_start = QDateTimeEdit(QDateTime.currentDateTime(), self)
        self.date_widget_start.setCalendarPopup(True)
        self.date_widget_start.setToolTip("Beginning of time")
        self.date_widget_start.setDisplayFormat("dd MMM yyyy hh:mm")
        ##      STO
        self.date_widget_stop = QDateTimeEdit(QDateTime.currentDateTime(), self)
        self.date_widget_stop.setCalendarPopup(True)
        self.date_widget_stop.setToolTip("Ending of time")
        self.date_widget_stop.setDisplayFormat("dd MMM yyyy hh:mm")
        # button.setCheckable(True)
        # retrieve_data_btn.setMaximumWidth(140)
        # view_db_btn.setMaximumWidth(140)
        # retrieve_data_btn.setMinimumWidth(140)
        # view_db_btn.setMinimumWidth(140)
        # button.setChecked(self.btn_ched)
        
        # self.setCentralWidget(button)'
        # left_side_size = QSize()
        # left_side_size.setWidth(100)
        # left_side_size.setHeight(15)
        
        # self.date_widget_start.setMaximumWidth(140)
        # self.date_widget_start.setMinimumWidth(140)
        # self.date_widget_stop.setMaximumWidth(140)
        # self.date_widget_stop.setMinimumWidth(140)
        ##      LR
        lr_split = QHBoxLayout()
        ##      LV
        left_side_layout = QVBoxLayout()
        left_side_layout.addWidget(self.date_widget_start)
        left_side_layout.addWidget(self.date_widget_stop)
        
        left_side_layout.addWidget(retrieve_data_btn)
        self.OOT_min_in = QLineEdit(self)
        self.OOT_max_in = QLineEdit(self)
        left_side_layout.addWidget(self.OOT_min_in)
        left_side_layout.addWidget(self.OOT_max_in)
        left_side_layout.addWidget(view_db_btn)
        
        left_side_layout.setContentsMargins(0,0,0,0)
        left_side_layout.setSpacing(0)
        left_side_layout.setGeometry(QRect(0,0,0,0))
        #left_side_layout.addSpacing(100)
        
        left_side_layout.update()
        ##      BSL
        bottom_spacing_layout = QVBoxLayout()
        # spacing_widget = QWidget()
        # spacing_widget_layout = QVBoxLayout()
        # spacing_widget.setLayout(spacing_widget_layout)
        spacer_label=QLabel("")
        # spacer_label.setMaximumWidth(140)
        # spacer_label.setMinimumWidth(140)
        bottom_spacing_layout.addWidget(spacer_label)
        bottom_spacing_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        # bottom_spacing_layout.setContentsMargins(0,0,0,0)
        # bottom_spacing_layout.setSpacing(0)
        # bottom_spacing_layout.setGeometry(QRect(0,0,0,0))
        #spacer = QSpacerItem(140,140)
        #spacer.setGeometry(QRect(100,100,100,100))
        left_side_layout.addLayout(bottom_spacing_layout)
        #left_side_layout.addSpacing(QLayout.maximumSize())
        ##      RV
        right_side_layout = QVBoxLayout()
        # alabel = QLabel("right side")
        # alabel.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)
        self.data_view = QTableView()
        data = []
        self.model = TableModel(data)
        self.data_view.setModel(self.model)
        right_side_layout.addWidget(self.data_view)
        #data_view.
        lr_split.addLayout(left_side_layout)
        lr_split.addWidget(self.data_view)
        central_widget = QWidget()
        central_widget.setLayout(lr_split)
        self.setCentralWidget(central_widget)
        
     
        
        # toolbar = QToolBar("Main Toolbar")
        # self.addToolBar(toolbar)
        btn_action_bkup = QAction("&Back up data base", self)
        btn_action_bkup.setStatusTip("Exports DB to path of choice.")
        btn_action_bkup.triggered.connect(self.onBtnActionFileClick)
        btn_action_restore = QAction("&Restore data base", self)
        btn_action_restore.triggered.connect(self.onBtnActionRestore)
        #toolbar.addAction(btn_action_file)
        btn_preferences = QAction("&Preferences", self)
        btn_preferences.triggered.connect(self.onBtnActionPreferencesClick)
        btn_about = QAction("&About", self)
        btn_about.triggered.connect(self.about)
        btn_help = QAction("&Help", self)
        btn_help.triggered.connect(self.help)
        menu = self.menuBar()
        file_menu = menu.addMenu("&File")
        file_menu.addAction(btn_action_bkup)
        file_menu.addAction(btn_action_restore)
        settings_menu = menu.addMenu("&Settings")
        settings_menu.addAction(btn_preferences)
        bar_btn_about = menu.addAction(btn_about)
        bar_btn_help = menu.addAction(btn_help)
        
        self.database = DewkDB()
        
        # cols = 6
        # firstDayCalendar = QCalendarWidget()
        # lastDayCalendar = QCalendarWidget()
        # firstDayCalendar.setGridVisible(True)
        # lastDayCalendar.setGridVisible(True)
        # firstDayCalendar.activated.connect(self.start_date)
        # lastDayCalendar.activated.connect(self.stop_date)
        # firstDayCalendar.setGeometry(0,0,500,500)
        # maintable = QTableWidget()
        # maintable.setRowCount(10)
        # maintable.setColumnCount(cols)
        # maintable.setHorizontalHeaderLabels(["Date","S/N","Area Code","Temp_1", "Hum_1", "t", "h"])
        # self.setCentralWidget(maintable)
        # self.addDockWidget(Qt.LeftDockWidgetArea,firstDayCalendar)
        #lastDayCalendar.setGeometry(0,501,)
        
    # def btn_clicked(self, ched, jet):
        # self.btn_ched = ched
        # print('clickd set: ', self.btn_ched, ' ', jet)
        
    # def start_date(self, dated):
        # return dated
        
    # def stop_date(self, dated):
        # return dated
        

    def onBtnActionFileClick(self, c):
        print("click: ", c)
        # TODO: backup restore TODO #2: tbd
    def onBtnActionPreferencesClick(self, c):
        print("preferences")
        # TODO: set db pathname and db filename TODO #2: COM settings TODO #3: dewk settings programmer
    def onBtnActionRestore(self, c):
        print("Restore Backup")
    def about(self):
        print("about")
        # TODO: pop up: se
    def help(self):
        print("help")
        
    def retrieveDataBtn(self, c):
        q=Query()
        dateStart = self.date_widget_start.date().toString("yyyy,M,d,0,0,0")
        dateStop = self.date_widget_stop.date().toString("yyyy,M,d,0,0,0")
        ss = f"{dateStart},{dateStop}"
        print(ss)
        dumpfilename = q.dumpDewk(ss)
        
        if dumpfilename == None:
            print("err not connected to dewk")
            return None
        I = Interpreter(dumpfilename)
        try:
            if I.checksumOfFile(I.fileToBeSum_checked(dumpfilename)) == 0:
                I.interpret_data_to_db()
            else:
                print("checksum fail redownload file")
        except:
            print("Checksum Failed: data might not be reliable")
        
            
    def viewDBBtn(self, c,):
        date_start = self.date_widget_start.date().toString("yyyy-MM-dd")
        date_stop =  self.date_widget_stop.date().toString("yyyy-MM-dd")
        print(date_start)
        
        datafromdb = self.database.getDBFromToDates(date_start, date_stop)
        print(datafromdb)
      
        data = self.database.datatable(datafromdb)
        print(data)
        # data = [
            # [51,8,4,6],
            # [8,8,6,21,8,4,6],
            # [7,8,6,2,8,4,6]
        # ]
        self.model = TableModel(data)
        self.data_view.setModel(self.model)



# dewk.setStyleSheet("""
    # QLabel {
        # background-color:"red";
    # }


# """)

if __name__ == '__main__':

    dewk = QApplication(sys.argv)
    window = MainWindow()
    window.show()

    sys.exit(dewk.exec())


    datetime.strptime('01','%m')

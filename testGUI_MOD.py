from PyQt6.QtGui import *
from PyQt6.QtWidgets import *
from PyQt6.QtCore import *
from PyQt6.QtGui import QPalette, QColor
from tableModel import TableModel
from dewkdb import DewkDB 
from datetime import datetime
from dewkQuery import Query, NoQuery
from dewkInterpreter import Interpreter
import sys


def qt_sql(qtDate):
    return f"{qtDate.year()}-{qtDate.month()}-{qtDate.day()}"
    

    
class MainWindow(QMainWindow):
    
    def __init__(self, *args, **kwargs):
        super(MainWindow, self).__init__(*args, **kwargs)
        self.database = DewkDB()
        self.setupUI()
        self.init_statusbar()
        self.dumpfilename = None
        
######################################################################################################
    def setupUI(self):
        self.setWindowTitle("The Dewk's Data Base Manager MOD")
        ## PROGRESS BAR
        #self.progress =  QProgressBar(self)
        #self.progress.setGeometry(200, 80, 250, 20)
        ## STATUS BAR
        self.statusBar().showMessage(str("Ready"))
        #self.setStatusBar()
        # stylesheet = (
            # "left_side_layout{color:lime;background-color:#333}"
        # )
        
        ##      RFD
        retrieveData_btn = QPushButton("&Retrieve from Dewk")
        retrieveData_btn.setToolTip('retrieveData_btn -> retrieveData()')
        retrieveData_btn.clicked.connect(self.retrieveData)
        ##      VDB
        view_db_btn = QPushButton("View from &DB")
        view_db_btn.clicked.connect(self.viewDBBtn)
        ##         STA
        self.date_widget_start = QDateTimeEdit(QDateTime.currentDateTime(), self)
        self.date_widget_start.setCalendarPopup(True)
        self.date_widget_start.setToolTip("Beginning of time")
        self.date_widget_start.setDisplayFormat("dd MMM yyyy hh:mm")
        self.date_widget_start.setMaximumWidth(140) ## ok
        self.date_widget_start.setMinimumWidth(140) ## ok
        ##      STO
        self.date_widget_stop = QDateTimeEdit(QDateTime.currentDateTime(), self)
        self.date_widget_stop.setCalendarPopup(True)
        self.date_widget_stop.setToolTip("Ending of time")
        self.date_widget_stop.setDisplayFormat("dd MMM yyyy hh:mm")
        self.date_widget_stop.setMaximumWidth(140) ## ok
        self.date_widget_stop.setMinimumWidth(140) ## ok
        ##    CF °C TO °F
        FC_btn = QPushButton("Farenheit")
        FC_btn.setCheckable(True)
        FC_btn.setMaximumWidth(140)
        FC_btn.setMinimumWidth(140)
        ## RETRIEVE DATA BTN
        retrieveData_btn.setMaximumWidth(140)
        view_db_btn.setMaximumWidth(140)
        retrieveData_btn.setMinimumWidth(140)
        view_db_btn.setMinimumWidth(140)
        ## MORE BTN
        show_more = QPushButton("Show More")
        show_more.setCheckable(True)
        show_more.setMaximumWidth(140)
        show_more.setMinimumWidth(140)
        ## OOT MIN MAX BOXES
        Temperature_OOT_label = QPushButton("Temperature OOT")
        Temperature_OOT_label.setCheckable(True)
        Temperature_OOT_label.setMaximumWidth(140)
        Temperature_OOT_label.setMinimumWidth(140)
        Humidity_OOT_label = QPushButton("Humidity OOT")
        Humidity_OOT_label.setCheckable(True)
        Humidity_OOT_label.setMaximumWidth(140)
        Humidity_OOT_label.setMinimumWidth(140)
        #temp
        self.temperature_OOT_min = QLineEdit(self) ## TODO
        self.temperature_OOT_min.setMaximumWidth(70)
        self.temperature_OOT_min.setMinimumWidth(70)
        self.temperature_OOT_max = QLineEdit(self) ## TODO
        self.temperature_OOT_max.setMaximumWidth(70)
        self.temperature_OOT_max.setMinimumWidth(70)
        #hum
        self.humidity_OOT_min = QLineEdit(self) ## TODO
        self.humidity_OOT_min.setMaximumWidth(70)
        self.humidity_OOT_min.setMinimumWidth(70)
        self.humidity_OOT_max = QLineEdit(self) ## TODO
        self.humidity_OOT_max.setMaximumWidth(70)
        self.humidity_OOT_max.setMinimumWidth(70)
        #button.setChecked(self.btn_ched)
        
        # self.setCentralWidget(button)'
        # left_side_size = QSize()
        # left_side_size.setWidth(100)
        # left_side_size.setHeight(15)
        
        
        
        ##      LR
        lr_split = QHBoxLayout()
        
        ##      LV
        left_side_layout = QVBoxLayout()
        left_side_layout.addWidget(self.date_widget_start)
        left_side_layout.addWidget(self.date_widget_stop)
        
        left_side_layout.addWidget(retrieveData_btn)
        
        
        temperature_OOT_layout = QHBoxLayout()
        temperature_OOT_layout.addWidget(self.temperature_OOT_min)
        temperature_OOT_layout.addWidget(self.temperature_OOT_max)
        
        humidity_OOT_layout = QHBoxLayout()
        humidity_OOT_layout.addWidget(self.humidity_OOT_min)
        humidity_OOT_layout.addWidget(self.humidity_OOT_max)
        
        left_side_layout.addWidget(Temperature_OOT_label)  ## temp oot lbl
        left_side_layout.addLayout(temperature_OOT_layout)
        
        left_side_layout.addWidget(Humidity_OOT_label)
        left_side_layout.addLayout(humidity_OOT_layout)
        
        left_side_layout.addWidget(view_db_btn)
        left_side_layout.addWidget(FC_btn)
        left_side_layout.addWidget(show_more)
        left_side_layout.setContentsMargins(0,0,0,0)
        #left_side_layout.setSpacing(0)
        #left_side_layout.setGeometry(QRect(0,0,0,0))
        #left_side_layout.addSpacing(100)
        
        left_side_layout.update()
        ##      BSL
        bottom_spacing_layout = QVBoxLayout()
        # spacing_widget = QWidget()
        # spacing_widget_layout = QVBoxLayout()
        # spacing_widget.setLayout(spacing_widget_layout)
        spacer_label=QLabel("SPACER LABERL")
        spacer_label.setMaximumWidth(140)
        spacer_label.setMinimumWidth(140)
        #spacer_label.setBackgorundColor(PySide6.QtGui.QColor.fromRgb(100,0,0,255))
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
        # self.data_view.setHorizontalHeader()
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
    
    def init_statusbar(self):
        self.progress_bar =  QProgressBar()
        self.progress_bar.setGeometry(0, 0, 10, 15)
        #self.progress_bar.setValue(50) # just hide it
        self.statusLabel = QLabel("Ready")
        #self.statusBar().showMessage(str("Ready")) ##  # # # # # status
        self.status = QStatusBar()
        self.status.addWidget( self.statusLabel)
        self.setStatusBar(self.status)
        self.progress_bar.setHidden(True)
        self.status.addPermanentWidget(self.progress_bar)
###################################################################################################### 

    def onBtnActionFileClick(self, c):
        print("click: ", c)
        # TODO: backup restore TODO #2: tbd
    def onBtnActionPreferencesClick(self, c):
        print("preferences")
        # TODO: set db pathname and db filename TODO #2: COM settings TODO #3: dewk settings programmer
    def onBtnActionRestore(self, c):
        print("Restore Backup")
    def about(self):
        q=Query()
        q.dewk_init()
        # TODO: pop up: se
    def help(self):
        print("help")
    def progressbar_fill(self, fill):
        """Change status bar fill amount"""
        print(fill)
        if fill <=0:
            self.progress_bar.setHidden(True)
        else:
            self.progress_bar.setHidden(False)
            self.progress_bar.setValue(fill)
            
        
    def retrieveData(self, c):
        dump_progress = 0
        self.query_thread = QThread()
        try:
            query=Query()
            query.moveToThread(self.query_thread)
            self.query_thread.started.connect(self.query.run)
            query.start_sig.connect(lambda: print("Query Started"))
            query.start_sig.connect(lambda: self.retrieveData_btn.setEnabled(False))
            query.progress_sig.connect(self.progressbar_fill)
            query.finish_sig.connect(self.query_thread.deleteLater)
            query.finish_sig.connect(self.query_thread.quit)          
            query.finish_sig.connect(lambda: self.retrieveData_btn.setEnabled(True))
            self.query_thread.start()
            
            
            dateStart = self.date_widget_start.date().toString("yyyy,M,d,0,0,0")
            dateStop = self.date_widget_stop.date().toString("yyyy,M,d,0,0,0")
            ss = f"{dateStart},{dateStop}"
            print(ss)
            self.query_thread.progress.connect(dump_progress)
            self.query_thread.dumpfilename.connect(self.dumpfilename)
        except:
            self.dumpfilename = None
            print("no COM")
            ## TO DO TEST OF PROGRESSBAR  ! ! ! ! !!
            self.query=NoQuery()
            self.query.moveToThread(self.query_thread)
            self.query_thread.started.connect(self.query.run)
            self.query.start_sig.connect(lambda: print("NoQuery Started"))
            self.query.start_sig.connect(lambda: self.retrieveData_btn.setEnabled(False))
            self.query.progress_sig.connect(self.progressbar_fill(dump_progress))
            self.query.finish_sig.connect(self.query_thread.deleteLater)
            self.query.finish_sig.connect(self.query_thread.quit)          
            self.query.finish_sig.connect(lambda: self.retrieveData_btn.setEnabled(True))
            #self.query.progress_sig(dump_progress)
            self.query_thread.start()
            
            
            dateStart = self.date_widget_start.date().toString("yyyy,M,d,0,0,0")
            dateStop = self.date_widget_stop.date().toString("yyyy,M,d,0,0,0")
            ss = f"{dateStart},{dateStop}"
            print(ss)
            
            
        ## Worker for q.dumpdewk(ss) -> progress_bar  = to q.progress
        try:
            self.query_thread.started.connect(self.query_thread.dumpdewk(ss))
        except:
            Print("Serial COM error.")
            self.query_thread.started.connect(self.query_thread.testdumpbar())
        # dumpfilename = self.query_thread.dumpDewk(ss)
        
        if self.dumpfilename == None:
            print("err not connected to dewk")
            return None
        I = Interpreter(self.dumpfilename)
        try:
            if I.is_data_intact(I.fileToBeSum_checked(self.dumpfilename)) == 0:
                self.database.insert_multiple(I.interpret_data())
            else:
                print("checksum fail redownload file")
        except:
            print("Checksum Failed: data might not be reliable")
        
    ## View data from database from selected date range
    def viewDBBtn(self, c,):
        self.statusBar().showMessage(str("Collecting data from database..."))
        date_start = self.date_widget_start.date().toString("yyyy-MM-dd")
        date_stop =  self.date_widget_stop.date().toString("yyyy-MM-dd")
        print(date_start)
        
        datafromdb = self.database.get_data_range_ymd(date_start, date_stop)
        print(datafromdb)
      
        data = self.database.get_all_data_lines(datafromdb)
        print(data)
        # data = [
            # [51,8,4,6],
            # [8,8,6,21,8,4,6],
            # [7,8,6,2,8,4,6]
        # ]
        self.model = TableModel(data)
        self.data_view.setModel(self.model)
        #self.statusBar().showMessage(str("Ready"))



# dewk.setStyleSheet("""
    # QLabel {
        # background-color:"red";
    # }


# """)

if __name__ == '__main__':

    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()

    sys.exit(app.exec())


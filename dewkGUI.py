
import sys
from PyQt6 import QtGui, QtWidgets
from testGUI import MainWindow


class dewkGUI(MainWindow):
    def __init__(self, *args, **kwargs):
        super(dewkGUI, self).__init__(*args, *kwargs)
        
        
        
if __name__ == '__main__':
    window = MainWindow()
    window.show()

    sys.exit(dewk.exec())


    datetime.strptime('01','%m')
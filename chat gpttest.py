import sys
from PyQt6.QtWidgets import QApplication, QMainWindow, QVBoxLayout, QWidget, QPushButton, QTableWidget, QTableWidgetItem, QFileDialog
from PyQt6.QtCore import QObject, QThread, pyqtSignal, pyqtSlot
import csv
import sqlite3

class Worker(QObject):
    data_ready = pyqtSignal(list, list)
    error = pyqtSignal(str)
    finished = pyqtSignal()

    def __init__(self, file_name):
        super().__init__()
        self.file_name = file_name

    @pyqtSlot()
    def run(self):
        try:
            with open(self.file_name, 'r', newline='', encoding='utf-8-sig') as file:
                reader = csv.reader(file)
                rows = list(reader)
        except Exception as exc:
            self.error.emit(f"Failed to read CSV: {exc}")
            self.finished.emit()
            return

        if not rows:
            self.data_ready.emit([], [])
            self.finished.emit()
            return

        headers = MyWindow.make_unique_headers(rows[0])
        data_rows = rows[1:]
        self.data_ready.emit(headers, data_rows)
        self.finished.emit()

class MyWindow(QMainWindow):
    def __init__(self):
        super().__init__()

        self.initUI()

    def initUI(self):
        self.setWindowTitle('Dynamic Table Example')

        central_widget = QWidget(self)
        self.setCentralWidget(central_widget)

        layout = QVBoxLayout(central_widget)

        # Create "Get Data" button
        self.get_data_button = QPushButton('Get Data', self)
        self.get_data_button.setToolTip('Get the data')
        self.get_data_button.clicked.connect(self.start_get_data_thread)
        layout.addWidget(self.get_data_button)

        # Create "Back Up" button
        back_up_button = QPushButton('Back Up', self)
        back_up_button.clicked.connect(self.backup_data)
        layout.addWidget(back_up_button)

        # Create dynamic table
        self.table_widget = QTableWidget(self)
        layout.addWidget(self.table_widget)

        # Initialize worker and thread
        self.worker = None
        self.thread = None

    def start_get_data_thread(self):
        if self.thread and self.thread.isRunning():
            return

        options = QFileDialog.Option.ReadOnly
        file_name, _ = QFileDialog.getOpenFileName(self, "Open CSV File", "", "CSV Files (*.csv);;All Files (*)", options=options)

        if file_name:
            # Create a new worker and thread
            self.worker = Worker(file_name)
            self.thread = QThread(self)
            self.worker.moveToThread(self.thread)

            self.thread.started.connect(self.worker.run)
            self.worker.data_ready.connect(self.handle_data_ready)
            self.worker.error.connect(self.handle_worker_error)
            self.worker.finished.connect(self.thread.quit)
            self.worker.finished.connect(self.worker.deleteLater)
            self.thread.finished.connect(self.thread.deleteLater)
            self.thread.finished.connect(self.handle_thread_finished)

            self.get_data_button.setEnabled(False)
            self.thread.start()

    def handle_thread_finished(self):
        self.worker = None
        self.thread = None
        self.get_data_button.setEnabled(True)

    def handle_data_ready(self, headers, data):
        self.populate_table(headers, data)

    def handle_worker_error(self, message):
        print(message)

    @staticmethod
    def make_unique_headers(headers):
        unique_headers = []
        used = {}
        for index, raw_header in enumerate(headers):
            base = str(raw_header).strip() or f"column_{index + 1}"
            key = base.lower()
            count = used.get(key, 0)
            if count == 0:
                candidate = base
            else:
                candidate = f"{base}_{count + 1}"
            used[key] = count + 1
            unique_headers.append(candidate)
        return unique_headers

    @staticmethod
    def quote_identifier(name):
        return '"' + name.replace('"', '""') + '"'

    def backup_data(self):
        column_count = self.table_widget.columnCount()
        if column_count == 0:
            return

        headers = []
        for col in range(column_count):
            header_item = self.table_widget.horizontalHeaderItem(col)
            header = header_item.text().strip() if header_item and header_item.text() else f"column_{col + 1}"
            headers.append(header)
        headers = self.make_unique_headers(headers)

        # Get data from the table
        data = []
        for row in range(self.table_widget.rowCount()):
            row_data = []
            for col in range(column_count):
                item = self.table_widget.item(row, col)
                row_data.append(item.text() if item else '')
            data.append(row_data)

        # Store data in a SQLite database file
        db_file, _ = QFileDialog.getSaveFileName(self, "Save Database File", "",
                                                 "SQLite Database Files (*.db);;All Files (*)")

        if db_file:
            connection = sqlite3.connect(db_file)
            try:
                cursor = connection.cursor()
                table_name = "my_table"
                quoted_columns = ", ".join(f"{self.quote_identifier(column)} TEXT" for column in headers)
                cursor.execute(f"CREATE TABLE IF NOT EXISTS {self.quote_identifier(table_name)} ({quoted_columns})")

                placeholders = ", ".join("?" for _ in headers)
                insert_columns = ", ".join(self.quote_identifier(column) for column in headers)
                cursor.executemany(
                    f"INSERT INTO {self.quote_identifier(table_name)} ({insert_columns}) VALUES ({placeholders})",
                    data
                )
                connection.commit()
            finally:
                connection.close()

    def populate_table(self, headers, data):
        self.table_widget.clear()

        if not headers:
            self.table_widget.setRowCount(0)
            self.table_widget.setColumnCount(0)
            return

        # Set row and column count based on the data
        self.table_widget.setRowCount(len(data))
        self.table_widget.setColumnCount(len(headers))
        self.table_widget.setHorizontalHeaderLabels(headers)

        # Populate the table with data
        for row, row_data in enumerate(data):
            row_values = list(row_data[:len(headers)])
            if len(row_values) < len(headers):
                row_values.extend('' for _ in range(len(headers) - len(row_values)))
            for col, col_data in enumerate(row_values):
                item = QTableWidgetItem(str(col_data))
                self.table_widget.setItem(row, col, item)

        # Resize columns to contents
        self.table_widget.resizeColumnsToContents()

    def closeEvent(self, event):
        if self.thread and self.thread.isRunning():
            self.thread.quit()
            self.thread.wait(3000)
        super().closeEvent(event)

def main():
    app = QApplication(sys.argv)
    window = MyWindow()
    window.setGeometry(100, 100, 800, 600)
    window.show()
    sys.exit(app.exec())

if __name__ == '__main__':
    main()

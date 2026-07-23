from PyQt6.QtGui import *
from PyQt6.QtWidgets import *
from PyQt6.QtCore import *
from tableModel import TableModel
from dewkdb import DewkDB, DewkDBError
from dewkQuery import Query, DewkCommError
from dewkInterpreter import Interpreter
from dewkAnalysis import detect_events, events_to_rows, EVENT_COLUMNS, c_to_f
from dewkSerialReset import reset_port, SerialResetError
import configparser
import sys
import traceback

# Human-friendly headers for the readings table (order matches
# DewkDB.READING_COLUMNS / DewkDB.get_readings()). The temperature column label
# depends on the active unit, so it is filled in by MainWindow._reading_headers().
READING_HEADERS = ["Timestamp", "Instrument", "Ch", "Sensor ID", "Serial",
                   "Temp {unit}", "Humidity %", "Interval s"]

# Index of the temperature column within a reading row / READING_HEADERS.
TEMP_COLUMN = 5


def message_box(parent, icon, title, text,
                buttons=QMessageBox.StandardButton.Ok, default=None):
    """Show a message box that also has a Copy button.

    QMessageBox has no built-in way to copy its text, which makes reporting
    errors (like serial failures) painful. This adds a "Copy" button that puts
    the message on the clipboard; because any QMessageBox button closes the
    dialog, clicking Copy simply reopens it (with a "Copied" hint) so the user
    can then dismiss it normally. The text is also selectable directly.

    Returns the StandardButton the user finally clicked (Copy never returns).
    """
    box = QMessageBox(parent)
    box.setIcon(icon)
    box.setWindowTitle(title)
    box.setText(text)
    box.setStandardButtons(buttons)
    if default is not None:
        box.setDefaultButton(default)
    box.setTextInteractionFlags(
        Qt.TextInteractionFlag.TextSelectableByMouse
        | Qt.TextInteractionFlag.TextSelectableByKeyboard
    )
    copy_btn = box.addButton("Copy", QMessageBox.ButtonRole.ActionRole)
    copy_btn.setToolTip("Copy this message to the clipboard")

    while True:
        box.exec()
        clicked = box.clickedButton()
        if clicked is copy_btn:
            QApplication.clipboard().setText(text)
            copy_btn.setText("Copied ✓")
            continue
        if clicked is None:  # closed via window X or Escape
            return QMessageBox.StandardButton.NoButton
        return box.standardButton(clicked)


def info_box(parent, title, text):
    return message_box(parent, QMessageBox.Icon.Information, title, text)


def warning_box(parent, title, text):
    return message_box(parent, QMessageBox.Icon.Warning, title, text)


def critical_box(parent, title, text):
    return message_box(parent, QMessageBox.Icon.Critical, title, text)


def is_port_open_error(text):
    """True if an error message looks like a wedged/blocked serial port.

    These are the failures a device reset can fix: the USB-serial driver has
    faulted ("not functioning" / error 31) or the port can't be opened.
    """
    text = (text or "").lower()
    return any(marker in text for marker in (
        "could not open serial port",
        "cannot configure port",
        "not functioning",
        "permissionerror",
        "access is denied",
    ))


def offer_port_reset(parent, port, error_text=None):
    """Offer to re-enumerate a wedged COM port; return True if a reset succeeded.

    Used both from the "Reset serial port" controls and automatically when a
    connection fails with a port-open error. The actual reset needs admin
    rights, so Windows shows a UAC prompt (handled inside reset_port).
    """
    if not port:
        warning_box(parent, "No port",
                    "No COM port is set. Choose one in Preferences first.")
        return False
    intro = f"{error_text}\n\n" if error_text else ""
    answer = message_box(
        parent, QMessageBox.Icon.Question, "Reset serial port",
        f"{intro}Reset {port} now? This disables and re-enables the USB adapter "
        f"— the software equivalent of unplugging and replugging it. Windows "
        f"will ask for administrator permission.",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    if answer != QMessageBox.StandardButton.Yes:
        return False
    try:
        detail = reset_port(port)
    except SerialResetError as e:
        warning_box(parent, "Reset failed", str(e))
        return False
    info_box(parent, "Port reset", detail)
    return True


class JobSignals(QObject):
    """Signals a background Job emits back to the GUI (main) thread."""
    progress = pyqtSignal(int, int)   # (done, total) -> determinate progress bar
    phase = pyqtSignal(str)           # coarse status text -> busy/marquee bar
    result = pyqtSignal(object)       # the job function's return value
    comm_error = pyqtSignal(str)      # a DewkCommError (expected, reportable)
    error = pyqtSignal(str)           # unexpected failure (traceback text)


class Job(QObject):
    """Runs a callable on a worker thread and reports back through signals.

    The callable receives the JobSignals so it can emit progress/phase updates
    as it runs. It must NOT touch Qt widgets (they belong to the main thread)
    nor the main-thread SQLite connection (sqlite3 connections are thread-bound
    -- a worker opens its own DewkDB and closes it; see DewkDB.close()).
    """

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.signals = JobSignals()

    @pyqtSlot()
    def run(self):
        try:
            result = self.fn(self.signals)
        except DewkCommError as err:
            # Expected, reportable problem (serial/device/checksum).
            self.signals.comm_error.emit(str(err))
        except Exception:
            self.signals.error.emit(traceback.format_exc())
        else:
            self.signals.result.emit(result)


class PreferencesDialog(QDialog):
    """Edit the serial settings in config.ini and test the DewK connection.

    The COM port must match the port the DewK is physically connected to; the
    port picker is populated from the ports the OS currently reports so the tech
    can pick the right one. "Test connection" opens the port and checks the
    device responds *using the values currently on screen* (via Query's override
    hook) without needing to save first.
    """

    CONFIG_FILE = "config.ini"
    SECTION = "default"

    # Editable serial parameters shown in the form.
    PARITY_OPTIONS = ["N", "E", "O", "M", "S"]      # None/Even/Odd/Mark/Space
    BYTESIZE_OPTIONS = ["5", "6", "7", "8"]
    STOPBITS_OPTIONS = ["1", "2"]
    BAUD_OPTIONS = ["1200", "2400", "4800", "9600", "19200", "38400", "57600", "115200"]

    # Default temperature unit choices: label shown to the tech -> config value.
    UNIT_OPTIONS = [("Fahrenheit (°F)", "F"), ("Celsius (°C)", "C")]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        self.setMinimumWidth(340)
        self._cfg = self._read_config()
        self._build_form()

    # ---- config read -------------------------------------------------------
    def _read_config(self):
        config = configparser.ConfigParser()
        config.optionxform = str  # preserve camelCase keys (biteSize, timeOut, ...)
        config.read(self.CONFIG_FILE)
        if config.has_section(self.SECTION):
            return dict(config[self.SECTION])
        return {}

    def _available_ports(self):
        try:
            from serial.tools import list_ports
            return list(list_ports.comports())
        except Exception:
            return []

    # ---- form --------------------------------------------------------------
    def _build_form(self):
        layout = QVBoxLayout(self)

        hint = QLabel(
            "The <b>port</b> must be the COM port the DewK is connected to. "
            "“Test connection” checks the values on screen; “Save” is what makes "
            "them stick — <b>Retrieve from Dewk uses the saved settings</b>, so "
            "test, then save."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        form = QFormLayout()

        # --- Display ---------------------------------------------------------
        display_label = QLabel("<b>Display</b>")
        form.addRow(display_label)

        # Default temperature unit. Stored as "F"/"C"; shown with friendly labels.
        self.unit_edit = QComboBox()
        for label, _value in self.UNIT_OPTIONS:
            self.unit_edit.addItem(label)
        current_unit = self._cfg.get("tempUnit", "F").strip().upper()
        for i, (_label, value) in enumerate(self.UNIT_OPTIONS):
            if value == current_unit:
                self.unit_edit.setCurrentIndex(i)
                break
        self.unit_edit.setToolTip(
            "Unit used to display temperatures and to read the temperature "
            "tolerance you type in the main window."
        )
        form.addRow("Default temp unit", self.unit_edit)

        # --- Serial connection ----------------------------------------------
        form.addRow(QLabel("<b>Serial connection</b>"))

        # Port: editable combo pre-filled with detected ports.
        self.port_edit = QComboBox()
        self.port_edit.setEditable(True)
        current_port = self._cfg.get("port", "")
        seen = set()
        for p in self._available_ports():
            self.port_edit.addItem(p.device)
            idx = self.port_edit.count() - 1
            if p.description:
                self.port_edit.setItemData(idx, p.description, Qt.ItemDataRole.ToolTipRole)
            seen.add(p.device)
        if current_port and current_port not in seen:
            self.port_edit.addItem(current_port)
        self.port_edit.setCurrentText(current_port)
        form.addRow("Port", self.port_edit)

        self.baud_edit = QComboBox()
        self.baud_edit.setEditable(True)
        self.baud_edit.addItems(self.BAUD_OPTIONS)
        self.baud_edit.setCurrentText(self._cfg.get("baud", "9600"))
        form.addRow("Baud", self.baud_edit)

        self.parity_edit = QComboBox()
        self.parity_edit.addItems(self.PARITY_OPTIONS)
        self.parity_edit.setCurrentText(self._cfg.get("parity", "N"))
        form.addRow("Parity", self.parity_edit)

        self.bytesize_edit = QComboBox()
        self.bytesize_edit.addItems(self.BYTESIZE_OPTIONS)
        self.bytesize_edit.setCurrentText(self._cfg.get("biteSize", "8"))
        form.addRow("Data bits", self.bytesize_edit)

        self.stopbits_edit = QComboBox()
        self.stopbits_edit.addItems(self.STOPBITS_OPTIONS)
        self.stopbits_edit.setCurrentText(self._cfg.get("stopBits", "1"))
        form.addRow("Stop bits", self.stopbits_edit)

        self.timeout_edit = QLineEdit(self._cfg.get("timeOut", "10"))
        form.addRow("Timeout (s)", self.timeout_edit)

        self.xonoff_edit = QCheckBox("Software flow control (XON/XOFF)")
        self.xonoff_edit.setChecked(self._as_bool(self._cfg.get("xOnOff", "0")))
        form.addRow("", self.xonoff_edit)

        self.rtscts_edit = QCheckBox("Hardware flow control (RTS/CTS)")
        self.rtscts_edit.setChecked(self._as_bool(self._cfg.get("rtscts", "0")))
        form.addRow("", self.rtscts_edit)

        layout.addLayout(form)

        # Buttons: Test on the left, Save/Cancel on the right.
        button_row = QHBoxLayout()
        test_btn = QPushButton("&Test connection")
        test_btn.clicked.connect(self._test_connection)
        button_row.addWidget(test_btn)
        reset_btn = QPushButton("&Reset port")
        reset_btn.setToolTip(
            "Re-enumerate the USB adapter (software unplug/replug) if the port "
            "is stuck with a “device not functioning” error. Needs admin (UAC)."
        )
        reset_btn.clicked.connect(self._reset_port)
        button_row.addWidget(reset_btn)
        button_row.addStretch(1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        button_row.addWidget(buttons)
        layout.addLayout(button_row)

    @staticmethod
    def _as_bool(value):
        return str(value).strip().lower() in ("1", "true", "yes", "on")

    def _collect_values(self):
        """Gather the on-screen settings as config-style string values."""
        return {
            "tempUnit": self.UNIT_OPTIONS[self.unit_edit.currentIndex()][1],
            "port": self.port_edit.currentText().strip(),
            "baud": self.baud_edit.currentText().strip(),
            "parity": self.parity_edit.currentText().strip(),
            "biteSize": self.bytesize_edit.currentText().strip(),
            "stopBits": self.stopbits_edit.currentText().strip(),
            "timeOut": self.timeout_edit.text().strip(),
            "xOnOff": "1" if self.xonoff_edit.isChecked() else "0",
            "rtscts": "1" if self.rtscts_edit.isChecked() else "0",
        }

    # ---- actions -----------------------------------------------------------
    def _test_connection(self):
        values = self._collect_values()
        if not values["port"]:
            warning_box(self, "No port", "Enter or select a COM port first.")
            return
        q = None
        try:
            q = Query(overrides=values)
            q.connect()
        except DewkCommError as err:
            # A wedged port (driver faulted / can't open) is fixable by resetting
            # the adapter, so offer that instead of a dead-end warning.
            if is_port_open_error(str(err)):
                offer_port_reset(self, values["port"], str(err))
            else:
                warning_box(self, "Connection failed", str(err))
            return
        except Exception as e:
            critical_box(self, "Connection error", f"Unexpected error:\n{e}")
            return
        finally:
            # Always release the (exclusive) port so the next open — Retrieve or
            # another test — isn't blocked by a leftover handle.
            if q is not None:
                q.close()

        # The test used the on-screen values, but Retrieve reads the saved
        # config. Offer to save now so the settings that just worked are the
        # ones actually used, avoiding a successful test then a failed grab.
        answer = message_box(
            self, QMessageBox.Icon.Question, "Connection OK",
            f"The DewK responded on {values['port']}.\n\n"
            "Save these settings now so “Retrieve from Dewk” uses them?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Save:
            self._save()

    def _reset_port(self):
        # Reset the port currently typed in the form (not necessarily saved yet),
        # so a tech can recover a stuck adapter mid-configuration.
        offer_port_reset(self, self.port_edit.currentText().strip())

    def _save(self):
        values = self._collect_values()
        try:
            self._write_config(values)
        except OSError as e:
            critical_box(self, "Could not save", str(e))
            return
        self.accept()

    def _write_config(self, values):
        """Update the managed keys in the [default] section in place.

        Line-based on purpose: it preserves the comments and layout in
        config.ini instead of rewriting the file with configparser.
        """
        try:
            with open(self.CONFIG_FILE, "r", encoding="utf-8") as f:
                lines = f.readlines()
        except FileNotFoundError:
            lines = [f"[{self.SECTION}]\n"]

        remaining = dict(values)
        out = []
        in_section = False
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                # Leaving the target section: flush any keys we never found.
                if in_section and remaining:
                    out.extend(f"{k} = {v}\n" for k, v in remaining.items())
                    remaining = {}
                in_section = (stripped == f"[{self.SECTION}]")
                out.append(line)
                continue
            if in_section and not stripped.startswith(("#", ";")) and "=" in line:
                key = line.split("=", 1)[0].strip()
                if key in remaining:
                    out.append(f"{key} = {remaining.pop(key)}\n")
                    continue
            out.append(line)

        if remaining:
            if not in_section:
                out.append(f"[{self.SECTION}]\n")
            out.extend(f"{k} = {v}\n" for k, v in remaining.items())

        with open(self.CONFIG_FILE, "w", encoding="utf-8") as f:
            f.writelines(out)


class MainWindow(QMainWindow):

    CONFIG_FILE = "config.ini"

    def __init__(self, *args, **kwargs):
        super(MainWindow, self).__init__(*args, **kwargs)
        self.database = DewkDB()
        # A worker thread can't reuse this main-thread sqlite3 connection, so it
        # opens its own DewkDB(self._db_filename); WAL mode lets them coexist.
        self._db_filename = self.database.filename
        self.dumpfilename = None
        # Active temperature unit ("F"/"C"); default Fahrenheit for the shop.
        self.temp_unit = self._read_temp_unit()
        # Which table is currently shown, so the unit toggle can re-render it.
        self._current_view = None
        # Background-job state (see _start_job). Only one job runs at a time.
        self._job_running = False
        self._job = None
        self._job_thread = None
        self.setupUI()
        self.init_statusbar()

    def _read_temp_unit(self):
        """Read the default temperature unit from config.ini (default 'F')."""
        config = configparser.ConfigParser()
        config.optionxform = str
        try:
            config.read(self.CONFIG_FILE)
            unit = config.get("default", "tempUnit", fallback="F")
        except configparser.Error:
            unit = "F"
        unit = unit.strip().upper()
        return unit if unit in ("F", "C") else "F"

    def _read_port(self):
        """Read the saved COM port from config.ini (empty string if unset)."""
        config = configparser.ConfigParser()
        config.optionxform = str
        try:
            config.read(self.CONFIG_FILE)
            return config.get("default", "port", fallback="").strip()
        except configparser.Error:
            return ""

    def setupUI(self):
        self.setWindowTitle("The Dewk's Data Base Manager")

        ##      Retrieve from device
        retrieveData_btn = QPushButton("&Retrieve from Dewk")
        retrieveData_btn.setToolTip('retrieveData_btn -> retrieveData()')
        retrieveData_btn.clicked.connect(self.retrieveData)
        ##      View from DB
        view_db_btn = QPushButton("View from &DB")
        view_db_btn.clicked.connect(self.viewDBBtn)
        ##      Temperature unit toggle (°F <-> °C)
        self.unit_toggle = QPushButton()
        self.unit_toggle.setToolTip(
            "Switch the temperature unit for the table and the tolerance you type."
        )
        self.unit_toggle.clicked.connect(self.toggleUnit)
        self.unit_toggle.setMaximumWidth(140)
        self.unit_toggle.setMinimumWidth(140)
        self._refresh_unit_toggle()
        ##      Find events (OOT / gaps report)
        find_events_btn = QPushButton("Find &events")
        find_events_btn.setToolTip(
            "Report out-of-tolerance periods and reading gaps in the selected range."
        )
        find_events_btn.clicked.connect(self.findEventsBtn)
        find_events_btn.setMaximumWidth(140)
        find_events_btn.setMinimumWidth(140)

        ##      Sensor filters (optional; blank = any)
        self.filter_nickname = QLineEdit(self)
        self.filter_nickname.setPlaceholderText("Sensor ID")
        self.filter_nickname.setMaximumWidth(140)
        self.filter_nickname.setMinimumWidth(140)
        self.filter_serial = QLineEdit(self)
        self.filter_serial.setPlaceholderText("Serial number")
        self.filter_serial.setMaximumWidth(140)
        self.filter_serial.setMinimumWidth(140)

        ##      Date range
        self.date_widget_start = QDateTimeEdit(QDateTime.currentDateTime(), self)
        self.date_widget_start.setCalendarPopup(True)
        self.date_widget_start.setToolTip("Beginning of time range")
        self.date_widget_start.setDisplayFormat("dd MMM yyyy hh:mm")
        self.date_widget_start.setMaximumWidth(140)
        self.date_widget_start.setMinimumWidth(140)
        self.date_widget_stop = QDateTimeEdit(QDateTime.currentDateTime(), self)
        self.date_widget_stop.setCalendarPopup(True)
        self.date_widget_stop.setToolTip("End of time range")
        self.date_widget_stop.setDisplayFormat("dd MMM yyyy hh:mm")
        self.date_widget_stop.setMaximumWidth(140)
        self.date_widget_stop.setMinimumWidth(140)

        retrieveData_btn.setMaximumWidth(140)
        retrieveData_btn.setMinimumWidth(140)
        view_db_btn.setMaximumWidth(140)
        view_db_btn.setMinimumWidth(140)

        ##      OOT tolerance toggles + min/max entry
        self.temperature_OOT_toggle = QPushButton("Temperature OOT")
        self.temperature_OOT_toggle.setCheckable(True)
        self.temperature_OOT_toggle.setToolTip("Flag temperatures outside min/max")
        self.temperature_OOT_toggle.setMaximumWidth(140)
        self.temperature_OOT_toggle.setMinimumWidth(140)
        self.humidity_OOT_toggle = QPushButton("Humidity OOT")
        self.humidity_OOT_toggle.setCheckable(True)
        self.humidity_OOT_toggle.setToolTip("Flag humidity outside min/max")
        self.humidity_OOT_toggle.setMaximumWidth(140)
        self.humidity_OOT_toggle.setMinimumWidth(140)

        self.temperature_OOT_min = QLineEdit(self)
        self.temperature_OOT_min.setPlaceholderText("min")
        self.temperature_OOT_min.setMaximumWidth(70)
        self.temperature_OOT_min.setMinimumWidth(70)
        self.temperature_OOT_max = QLineEdit(self)
        self.temperature_OOT_max.setPlaceholderText("max")
        self.temperature_OOT_max.setMaximumWidth(70)
        self.temperature_OOT_max.setMinimumWidth(70)

        self.humidity_OOT_min = QLineEdit(self)
        self.humidity_OOT_min.setPlaceholderText("min")
        self.humidity_OOT_min.setMaximumWidth(70)
        self.humidity_OOT_min.setMinimumWidth(70)
        self.humidity_OOT_max = QLineEdit(self)
        self.humidity_OOT_max.setPlaceholderText("max")
        self.humidity_OOT_max.setMaximumWidth(70)
        self.humidity_OOT_max.setMinimumWidth(70)

        ##      Layout: left control panel
        lr_split = QHBoxLayout()
        left_side_layout = QVBoxLayout()
        left_side_layout.addWidget(self.date_widget_start)
        left_side_layout.addWidget(self.date_widget_stop)
        left_side_layout.addWidget(retrieveData_btn)
        left_side_layout.addWidget(self.filter_nickname)
        left_side_layout.addWidget(self.filter_serial)

        temperature_OOT_layout = QHBoxLayout()
        temperature_OOT_layout.addWidget(self.temperature_OOT_min)
        temperature_OOT_layout.addWidget(self.temperature_OOT_max)
        humidity_OOT_layout = QHBoxLayout()
        humidity_OOT_layout.addWidget(self.humidity_OOT_min)
        humidity_OOT_layout.addWidget(self.humidity_OOT_max)

        left_side_layout.addWidget(self.unit_toggle)
        left_side_layout.addWidget(self.temperature_OOT_toggle)
        left_side_layout.addLayout(temperature_OOT_layout)
        left_side_layout.addWidget(self.humidity_OOT_toggle)
        left_side_layout.addLayout(humidity_OOT_layout)

        left_side_layout.addWidget(view_db_btn)
        left_side_layout.addWidget(find_events_btn)
        left_side_layout.addStretch(1)
        left_side_layout.setContentsMargins(0, 0, 0, 0)

        ##      Layout: right table view
        self.data_view = QTableView()
        self.model = TableModel([], self._reading_headers())
        self.data_view.setModel(self.model)
        self.data_view.horizontalHeader().setStretchLastSection(True)

        lr_split.addLayout(left_side_layout)
        lr_split.addWidget(self.data_view)
        central_widget = QWidget()
        central_widget.setLayout(lr_split)
        self.setCentralWidget(central_widget)

        ##      Menu bar
        btn_action_bkup = QAction("&Back up data base", self)
        btn_action_bkup.setStatusTip("Exports DB to path of choice.")
        btn_action_bkup.triggered.connect(self.onBtnActionFileClick)
        btn_action_restore = QAction("&Restore data base", self)
        btn_action_restore.triggered.connect(self.onBtnActionRestore)
        btn_preferences = QAction("&Preferences", self)
        btn_preferences.triggered.connect(self.onBtnActionPreferencesClick)
        btn_reset_port = QAction("&Reset serial port", self)
        btn_reset_port.setStatusTip(
            "Re-enumerate the USB serial adapter if the port is stuck (needs admin)."
        )
        btn_reset_port.triggered.connect(self.resetSerialPort)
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
        settings_menu.addAction(btn_reset_port)
        menu.addAction(btn_about)
        menu.addAction(btn_help)

        # Controls to disable while a background job runs, so a second job can't
        # be launched on top of a running one (see _set_controls_enabled).
        self._job_controls = [
            retrieveData_btn, view_db_btn, find_events_btn,
            self.unit_toggle, self.temperature_OOT_toggle,
            self.humidity_OOT_toggle, btn_preferences, btn_reset_port,
        ]

    def init_statusbar(self):
        self.progress_bar = QProgressBar()
        self.progress_bar.setGeometry(0, 0, 10, 15)
        self.statusLabel = QLabel("Ready")
        # Red warning shown only while the serial link is live (Retrieve): a
        # premature unplug severs the transfer and can wedge the port. Hidden
        # otherwise so it doesn't cry wolf during DB-only View/Find jobs.
        self.serial_warning_label = QLabel(
            "⚠ Data transferring — do not touch or unplug the serial cable.")
        self.serial_warning_label.setStyleSheet("color: red; font-weight: bold;")
        self.serial_warning_label.setHidden(True)
        self.status = QStatusBar()
        self.status.addWidget(self.statusLabel)
        self.status.addWidget(self.serial_warning_label)
        self.setStatusBar(self.status)
        self.progress_bar.setHidden(True)
        self.status.addPermanentWidget(self.progress_bar)

    # ---- menu handlers -----------------------------------------------------
    def onBtnActionFileClick(self, c):
        pass  # TODO: DB backup to a chosen path.

    def onBtnActionPreferencesClick(self, c):
        # Edit config.ini (COM port, baud, parity, timeout, flow control) and
        # test the DewK connection from within the GUI. config.ini is git-ignored
        # because it is machine-specific, so each tech configures their serial
        # settings here rather than editing the file by hand.
        # TODO (later): also expose DB path/filename and DewK device settings
        # (sensor nicknames, reader options) via serialized messages to the 1620.
        dialog = PreferencesDialog(self)
        if dialog.exec():
            # Adopt the (possibly changed) default unit and re-render.
            new_unit = self._read_temp_unit()
            if new_unit != self.temp_unit:
                self.temp_unit = new_unit
                self._refresh_unit_toggle()
                self._rerender_current_view()

    def onBtnActionRestore(self, c):
        pass  # TODO: restore DB from a chosen backup.

    def resetSerialPort(self, c=None):
        # Recover the saved port when it's wedged (e.g. after a failed run left
        # the CH340 driver faulted). Offer_port_reset handles the empty-port case.
        offer_port_reset(self, self._read_port())

    def about(self):
        info_box(self, "About", "The Dewk's Data Base Manager")

    def help(self):
        pass  # TODO: show help.

    def progressbar_fill(self, fill):
        """Change status bar fill amount."""
        if fill <= 0:
            self.progress_bar.setHidden(True)
        else:
            self.progress_bar.setHidden(False)
            self.progress_bar.setValue(fill)

    # ---- background job runner ---------------------------------------------
    # One reusable QThread runner backs every long operation (retrieve, view,
    # find) so the window stays responsive instead of freezing. It uses the
    # canonical QObject-worker + moveToThread pattern: the job callable runs on
    # the worker thread and reports back through JobSignals, which Qt delivers
    # as queued slot calls on the main (GUI) thread.
    def _start_job(self, fn, on_result, *, busy_text="Working…",
                   comm_error_port=None, warn_serial=False):
        """Run fn(signals) on a worker thread; on_result(value) on the GUI thread.

        busy_text        -- initial status shown while the bar sweeps.
        comm_error_port  -- if a DewkCommError looks like a wedged port, offer to
                            reset this port (mirrors the old inline retrieve UX).
        warn_serial      -- show the red "don't touch the cable" warning for the
                            duration (only for jobs that use the serial link).
        """
        if self._job_running:
            info_box(self, "Please wait",
                     "A task is already running. Let it finish before starting "
                     "another.")
            return

        self._job_running = True
        self._set_controls_enabled(False)
        self.serial_warning_label.setHidden(not warn_serial)
        self._begin_progress(busy_text)

        thread = QThread(self)
        job = Job(fn)
        job.moveToThread(thread)
        thread.started.connect(job.run)

        job.signals.progress.connect(self._on_job_progress)
        job.signals.phase.connect(self._on_job_phase)
        job.signals.result.connect(on_result)
        job.signals.comm_error.connect(
            lambda msg: self._on_job_comm_error(msg, comm_error_port))
        job.signals.error.connect(self._on_job_error)

        # Any terminal signal ends the thread. on_result / the error handlers are
        # connected first, so (queued, connection-order delivery) they run before
        # _on_job_done, which only tears the job state down.
        job.signals.result.connect(thread.quit)
        job.signals.comm_error.connect(thread.quit)
        job.signals.error.connect(thread.quit)

        thread.finished.connect(job.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._on_job_done)

        # Keep references so neither is garbage-collected mid-run.
        self._job = job
        self._job_thread = thread
        thread.start()

    def _set_controls_enabled(self, enabled):
        for control in self._job_controls:
            control.setEnabled(enabled)

    def _begin_progress(self, text):
        """Show the status bar with a busy/marquee sweep and a message."""
        self.statusLabel.setText(text)
        self.progress_bar.setRange(0, 0)  # 0..0 == indeterminate marquee
        self.progress_bar.setHidden(False)

    @pyqtSlot(str)
    def _on_job_phase(self, text):
        """Coarse stage update: message + busy sweep (no known percentage)."""
        self.statusLabel.setText(text)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setHidden(False)

    @pyqtSlot(int, int)
    def _on_job_progress(self, done, total):
        """Per-block download progress: a real percentage when total is known."""
        self.progress_bar.setHidden(False)
        if total > 0:
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(done)
            self.statusLabel.setText(
                f"Downloading from the DewK… block {done} of {total}")
        else:
            self.progress_bar.setRange(0, 0)

    @pyqtSlot()
    def _on_job_done(self):
        """Tear down after any job outcome. Does NOT set the status label —
        on_result / the error handlers already ran and set the final message."""
        self._job_running = False
        self._job = None
        self._job_thread = None
        self._set_controls_enabled(True)
        self.serial_warning_label.setHidden(True)
        self.progress_bar.setHidden(True)
        self.progress_bar.setRange(0, 100)

    def _on_job_comm_error(self, msg, port):
        """Expected device/serial problem: offer a reset for a wedged port."""
        if port and is_port_open_error(msg):
            offer_port_reset(self, port, msg)
        else:
            warning_box(self, "Could not complete the task", msg)
        self.statusLabel.setText("Ready")

    def _on_job_error(self, tb):
        """Unexpected failure: show the traceback (copyable) and reset status."""
        critical_box(self, "Unexpected error",
                     "An unexpected error occurred.\n\n" + tb)
        self.statusLabel.setText("Ready")

    # ---- device retrieval --------------------------------------------------
    def retrieveData(self, c=None):
        # Read the date range on the GUI thread (widgets belong here), then hand
        # the actual download/interpret/store off to a worker thread.
        dateStart = self.date_widget_start.date().toString("yyyy,M,d,0,0,0")
        dateStop = self.date_widget_stop.date().toString("yyyy,M,d,0,0,0")
        datarange = f"{dateStart},{dateStop}"

        self._start_job(
            lambda signals: self._retrieve_job(signals, datarange),
            self._retrieve_succeeded,
            busy_text="Connecting to the DewK…",
            comm_error_port=self._read_port(),
            warn_serial=True,
        )

    def _retrieve_job(self, signals, datarange):
        """Worker thread: download the dump, interpret it, store it.

        Opens its own DewkDB (sqlite3 connections are thread-bound). Returns a
        small summary dict for _retrieve_succeeded to report on the GUI thread.
        """
        q = Query()
        dumpfilename = q.dumpDewk(
            datarange,
            progress_cb=signals.progress.emit,
            phase_cb=signals.phase.emit,
        )

        signals.phase.emit("Verifying and interpreting data…")
        with Interpreter(dumpfilename) as interpreter:
            if not interpreter.is_data_intact(dumpfilename):
                raise DewkCommError(
                    "Checksum failed on the downloaded data. "
                    "Please try retrieving again.")
            interpreter.start()

            signals.phase.emit("Storing readings…")
            db = DewkDB(self._db_filename)
            try:
                rows_stored = db.store_blocks(interpreter.to_db_blocks())
            finally:
                db.close()

        return {"dump": dumpfilename, "rows": rows_stored}

    @pyqtSlot(object)
    def _retrieve_succeeded(self, res):
        self.dumpfilename = res["dump"]
        self.statusLabel.setText("Ready")
        info_box(
            self, "Retrieve complete",
            f"Data retrieved, interpreted and stored successfully.\n\n"
            f"Dump file: {res['dump']}\n"
            f"Reading rows offered to DB: {res['rows']} "
            f"(existing duplicates ignored)."
        )

    # ---- shared helpers ----------------------------------------------------
    def _range_bounds(self):
        """Return (start, end) as 'yyyy-MM-dd HH:mm:ss' from the date widgets."""
        fmt = "yyyy-MM-dd HH:mm:ss"
        return (self.date_widget_start.dateTime().toString(fmt),
                self.date_widget_stop.dateTime().toString(fmt))

    def _sensor_filters(self):
        """Return (nickname, serial) filter strings, or None when left blank."""
        nickname = self.filter_nickname.text().strip() or None
        serial = self.filter_serial.text().strip() or None
        return nickname, serial

    def _show_table(self, data, headers):
        self.model = TableModel(data, headers)
        self.data_view.setModel(self.model)

    # ---- temperature unit --------------------------------------------------
    def _unit_symbol(self):
        return "°F" if self.temp_unit == "F" else "°C"

    def _reading_headers(self):
        """READING_HEADERS with the temperature column labelled for the unit."""
        return [h.format(unit=self._unit_symbol()) for h in READING_HEADERS]

    def _refresh_unit_toggle(self):
        """Relabel the toggle to show the unit it will switch to."""
        self.unit_toggle.setText(f"Units: {self._unit_symbol()}")

    def toggleUnit(self, c=None):
        self.temp_unit = "C" if self.temp_unit == "F" else "F"
        self._refresh_unit_toggle()
        self._rerender_current_view()

    def _rerender_current_view(self):
        """Re-run whichever table was last shown so it reflects the unit."""
        if self._current_view == "readings":
            self.viewDBBtn()
        elif self._current_view == "events":
            self.findEventsBtn()

    def _display_readings(self, rows):
        """Copy reading rows, converting the temperature column to the unit."""
        if self.temp_unit != "F":
            return rows
        out = []
        for row in rows:
            row = list(row)
            if row[TEMP_COLUMN] is not None:
                row[TEMP_COLUMN] = c_to_f(row[TEMP_COLUMN])
            out.append(row)
        return out

    @staticmethod
    def _read_limits(min_edit, max_edit):
        """Parse numeric (low, high) tolerance from two line edits."""
        try:
            low = float(min_edit.text())
            high = float(max_edit.text())
        except ValueError:
            raise ValueError("Enter numeric min and max tolerance values.")
        if low > high:
            raise ValueError("Tolerance min must not be greater than max.")
        return low, high

    # ---- table buttons -----------------------------------------------------
    def viewDBBtn(self, c=None):
        # Capture the query inputs on the GUI thread; the DB read runs in a
        # worker (which opens its own DewkDB — connections are thread-bound).
        self._current_view = "readings"
        start, end = self._range_bounds()
        nickname, serial = self._sensor_filters()
        db_filename = self._db_filename

        def job(signals):
            db = DewkDB(db_filename)
            try:
                cursor = db.get_readings(start, end, nickname, serial)
                return db.get_all_data_lines(cursor)
            finally:
                db.close()

        self._start_job(job, self._readings_loaded,
                        busy_text="Collecting data from database…")

    @pyqtSlot(object)
    def _readings_loaded(self, data):
        self._show_table(self._display_readings(data), self._reading_headers())
        self.statusLabel.setText(f"Ready — {len(data)} reading(s)")

    def findEventsBtn(self, c=None):
        self._current_view = "events"
        start, end = self._range_bounds()
        nickname, serial = self._sensor_filters()

        # Validate the tolerances on the GUI thread so a bad entry is reported
        # immediately without spinning up a worker.
        try:
            temp_limits = None
            if self.temperature_OOT_toggle.isChecked():
                temp_limits = self._read_limits(
                    self.temperature_OOT_min, self.temperature_OOT_max)
            hum_limits = None
            if self.humidity_OOT_toggle.isChecked():
                hum_limits = self._read_limits(
                    self.humidity_OOT_min, self.humidity_OOT_max)
        except ValueError as err:
            warning_box(self, "Invalid tolerance", str(err))
            return

        unit = self.temp_unit
        db_filename = self._db_filename

        def job(signals):
            db = DewkDB(db_filename)
            try:
                cursor = db.get_readings(start, end, nickname, serial)
                rows = db.get_all_data_lines(cursor)
            finally:
                db.close()
            # temp_limits are typed in the active unit; detect_events converts
            # them to stored °C for comparison and reports events in that unit.
            return detect_events(rows, temp_limits=temp_limits,
                                 hum_limits=hum_limits, temp_unit=unit)

        self._start_job(job, self._events_loaded,
                        busy_text="Analyzing readings…")

    @pyqtSlot(object)
    def _events_loaded(self, events):
        self._show_table(events_to_rows(events), list(EVENT_COLUMNS))
        self.statusLabel.setText(f"Ready — {len(events)} event(s) found")


if __name__ == '__main__':
    app = QApplication(sys.argv)
    try:
        window = MainWindow()
    except DewkDBError as err:
        # The database can't be opened (e.g. an old, incompatible file). Show a
        # clear, copyable message instead of dying with a traceback on startup.
        critical_box(None, "Database error", str(err))
        sys.exit(1)
    window.show()
    sys.exit(app.exec())

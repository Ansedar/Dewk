from tkinter import dialog

from PyQt6.QtGui import *
from PyQt6.QtWidgets import *
from PyQt6.QtCore import *
from PyQt6.QtPrintSupport import *
from tableModel import TableModel
from dewkTableFilter import ColumnFilterProxy, FilterHeaderView
from dewkdb import DewkDB, DewkDBError
from dewkQuery import Query, DewkCommError
from dewkInterpreter import Interpreter
from dewkAnalysis import (detect_events, events_to_rows, events_sort_keys,
                          EVENT_COLUMNS, c_to_f, oot_readings, oot_runs,
                          EVENT_GAP, _parse_ts)
from dewkReport import (ReportMeta, build_report_html, write_report_xlsx,
                        limits_from_minmax, load_report_identity)
from dewkSerialReset import reset_port, SerialResetError
from dewkConstants import TIME_INTERVAL_LIST
import dewkMeta
import dewkExport
from dewkFilters import FilterProfile, load_profiles, save_profiles
import dewkCauses
from dewkCauses import event_key
from pathlib import Path
import configparser
import sqlite3
import urllib.request
import urllib.parse
import sys
import json
import traceback
from dewkOllama import (
    check_ollama, list_models, AnalysisWorker,
    DEFAULT_HOST, DEFAULT_MODEL,
)

def resource_path(name):
    """Return the path to a bundled resource.

    When frozen by PyInstaller the app runs from a temporary extraction dir
    exposed as sys._MEIPASS; otherwise resources sit next to this file.
    """
    base = getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)
    return str(Path(base) / name)

# Human-friendly headers for the readings table (order matches
# DewkDB.READING_COLUMNS / DewkDB.get_readings()). The temperature column label
# depends on the active unit, so it is filled in by MainWindow._reading_headers().
READING_HEADERS = ["Timestamp", "Instrument", "Ch", "Sensor ID", "Serial",
                   "Temp {unit}", "Humidity %", "Interval s", "Cause"]

# Columns of the compact view: one row per out-of-tolerance condition.
COMPACT_HEADERS = ["Instrument", "Start", "1st OOT", "End", "End reading",
                   "Sensor Serial", "Avg T", "Avg H"]

# Indices within a reading row / READING_HEADERS.
TEMP_COLUMN = 5
SERIAL_COLUMN = 4
INSTRUMENT_COLUMN = 1
NICKNAME_COLUMN = 3

# Maps the "Report by" combo selection to a reading-row column index,
# the table header text, and the event-dict attribute that holds the same value.
REPORT_COLUMN = {
    "Sensor Serial": SERIAL_COLUMN,
    "Instrument Serial": INSTRUMENT_COLUMN,
    "Sensor ID": NICKNAME_COLUMN,
}
REPORT_HEADER = {
    "Sensor Serial": "Serial",
    "Instrument Serial": "Instrument",
    "Sensor ID": "Sensor ID",
}
REPORT_ATTR = {
    "Sensor Serial": "serial",
    "Instrument Serial": "instrument",
    "Sensor ID": "nickname",
}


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
                    "No COM port is set. Choose one in Comms first.")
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


class CommsDialog(QDialog):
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
        self.setWindowTitle("Comms")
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

        # Data retention: readings older than this many days are purged (0 =
        # keep forever). Applied on startup and via Settings -> Purge old data.
        self.retention_edit = QLineEdit(self._cfg.get("purgeDays", "0"))
        self.retention_edit.setToolTip(
            "Automatically delete readings older than this many days on startup. "
            "0 keeps everything. Purging is permanent — back up first."
        )
        form.addRow("Data retention (days)", self.retention_edit)

        # --- Report header ---------------------------------------------------
        # Shop id and the limits citation are deployment-specific. They stay out
        # of the repository: blank fields print the neutral placeholders.
        form.addRow(QLabel("<b>Report header</b>"))

        self.shop_edit = QLineEdit(self._cfg.get("shopId", ""))
        self.shop_edit.setPlaceholderText("<SHOP_ID>")
        self.shop_edit.setToolTip(
            "Printed as SHOP:<id> on the out-of-tolerance deviation chart. "
            "Leave blank to keep the <SHOP_ID> placeholder."
        )
        form.addRow("Shop ID", self.shop_edit)

        self.limits_ref_edit = QLineEdit(self._cfg.get("limitsReference", ""))
        self.limits_ref_edit.setPlaceholderText("<LIMITS_REFERENCE>")
        self.limits_ref_edit.setToolTip(
            "Citation printed on the deviation chart (the document the "
            "tolerances follow). Leave blank to keep the <LIMITS_REFERENCE> "
            "placeholder."
        )
        form.addRow("Limits reference", self.limits_ref_edit)

        # --- Import ----------------------------------------------------------
        form.addRow(QLabel("<b>Import</b>"))

        # Readings the DewK logged with nothing plugged into a channel. Keeping
        # them means an unplugged period is reported as "No sensor" instead of
        # vanishing and resurfacing later as an unexplained gap.
        self.no_sensor_edit = QCheckBox("Keep readings logged with no sensor attached")
        self.no_sensor_edit.setChecked(
            self._as_bool(self._cfg.get("storeNoSensorBlocks", "1")))
        self.no_sensor_edit.setToolTip(
            "The DewK logs a constant sentinel value when a channel has no "
            "sensor. Keeping those readings lets the events view report the "
            "disconnection itself. Uncheck to discard them at import."
        )
        form.addRow("", self.no_sensor_edit)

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
            "purgeDays": self.retention_edit.text().strip() or "0",
            "shopId": self.shop_edit.text().strip(),
            "limitsReference": self.limits_ref_edit.text().strip(),
            "storeNoSensorBlocks": "1" if self.no_sensor_edit.isChecked() else "0",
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
        # Guard the retention value so a typo can't wedge startup purging.
        try:
            if int(values["purgeDays"]) < 0:
                raise ValueError
        except ValueError:
            warning_box(self, "Invalid retention",
                        "Data retention must be a whole number of days (0 = keep forever).")
            return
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


class AboutDialog(QDialog):
    """Program identity, credits, usage policy and legal disclaimer.

    All text comes from dewkMeta so version/author live in one place. The body
    is a read-only, selectable text area and there is a Copy button, matching
    the copy-friendly pattern used by message_box elsewhere.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("About")
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)

        title = QLabel(f"<h2>{dewkMeta.APP_NAME}</h2>")
        layout.addWidget(title)
        subtitle = QLabel(
            f"Version {dewkMeta.__version__}<br>{dewkMeta.copyright_line()}"
        )
        layout.addWidget(subtitle)

        author_bits = [f"<b>Author:</b> {dewkMeta.AUTHOR}"]
        if dewkMeta.ORG:
            author_bits.append(f"<b>Organization:</b> {dewkMeta.ORG}")
        if dewkMeta.CONTACT:
            author_bits.append(f"<b>Contact:</b> {dewkMeta.CONTACT}")
        author = QLabel("<br>".join(author_bits))
        author.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        author.setOpenExternalLinks(True)
        layout.addWidget(author)

        self._body_text = (
            f"{dewkMeta.APP_NAME} {dewkMeta.__version__}\n"
            f"{dewkMeta.copyright_line()}\n\n"
            f"USAGE POLICY\n{dewkMeta.USAGE_POLICY}\n\n"
            f"BUILT WITH\n{dewkMeta.credits_text()}\n\n"
            f"DISCLAIMER\n{dewkMeta.DISCLAIMER}"
        )
        body = QTextEdit()
        body.setReadOnly(True)
        body.setPlainText(self._body_text)
        body.setMinimumHeight(280)
        layout.addWidget(body)

        buttons = QDialogButtonBox()
        copy_btn = buttons.addButton("Copy", QDialogButtonBox.ButtonRole.ActionRole)
        copy_btn.clicked.connect(
            lambda: QApplication.clipboard().setText(self._body_text)
        )
        close_btn = buttons.addButton(QDialogButtonBox.StandardButton.Close)
        close_btn.clicked.connect(self.accept)
        layout.addWidget(buttons)


class SensorListDialog(QDialog):
    """Read-only roster of every sensor known to the database.

    Reuses TableModel + DewkDB.list_sensors() so the same rendering/formatting
    as the main table applies. Purely informational; there is nothing to edit.
    """

    def __init__(self, database, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Known sensors")
        self.setMinimumSize(640, 320)
        layout = QVBoxLayout(self)

        rows = database.get_all_data_lines(database.list_sensors())
        layout.addWidget(QLabel(f"{len(rows)} sensor(s) on record:"))

        view = QTableView()
        view.setModel(TableModel(rows, list(database.SENSOR_COLUMNS)))
        view.horizontalHeader().setStretchLastSection(True)
        view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        layout.addWidget(view)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        buttons.button(QDialogButtonBox.StandardButton.Close).clicked.connect(self.accept)
        layout.addWidget(buttons)


class InstrumentAliasDialog(QDialog):
    """Give each instrument (reader) a nickname to show instead of its serial.

    Lists every instrument serial the database knows, plus any that already
    have an alias, and lets the tech add serials by hand — e.g. to name a
    reader before its first download. Known serials are fixed; added rows can
    be edited or removed. Blank aliases are dropped on save.
    """

    def __init__(self, known_serials, aliases, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Instrument aliases")
        self.setMinimumSize(460, 340)
        self.result_aliases = dict(aliases)
        self._known = set(known_serials)

        layout = QVBoxLayout(self)
        hint = QLabel(
            "Set a nickname for each instrument. Turn on "
            "<b>View ▸ Show instrument aliases</b> to see it in the table "
            "instead of the instrument ID.")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Instrument ID", "Alias"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        for serial in sorted(self._known | set(aliases)):
            self._append_row(serial, aliases.get(serial, ""),
                             editable_id=serial not in self._known)
        self.table.resizeColumnToContents(0)
        layout.addWidget(self.table)

        row_btns = QHBoxLayout()
        add_btn = QPushButton("Add instrument")
        add_btn.clicked.connect(self._add)
        remove_btn = QPushButton("Remove")
        remove_btn.setToolTip(
            "Remove an instrument added by hand (a known instrument's alias "
            "is cleared instead).")
        remove_btn.clicked.connect(self._remove)
        row_btns.addWidget(add_btn)
        row_btns.addWidget(remove_btn)
        row_btns.addStretch(1)
        layout.addLayout(row_btns)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save_and_close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _append_row(self, serial, alias, editable_id):
        row = self.table.rowCount()
        self.table.insertRow(row)
        id_item = QTableWidgetItem(serial)
        if not editable_id:
            id_item.setFlags(id_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            id_item.setToolTip("Known instrument (from downloaded data)")
        self.table.setItem(row, 0, id_item)
        self.table.setItem(row, 1, QTableWidgetItem(alias))
        return row

    def _add(self):
        row = self._append_row("", "", editable_id=True)
        self.table.setCurrentCell(row, 0)
        self.table.editItem(self.table.item(row, 0))

    def _remove(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            serial = self.table.item(row, 0).text().strip()
            if serial in self._known:
                self.table.item(row, 1).setText("")
            else:
                self.table.removeRow(row)

    def _save_and_close(self):
        aliases = {}
        seen = set()
        for row in range(self.table.rowCount()):
            serial = self.table.item(row, 0).text().strip()
            alias = self.table.item(row, 1).text().strip()
            if not serial:
                if alias:
                    warning_box(self, "Missing instrument ID",
                                f"The alias “{alias}” has no instrument ID.")
                    return
                continue
            if serial in seen:
                warning_box(self, "Duplicate instrument",
                            f"Instrument “{serial}” is listed more than once.")
                return
            seen.add(serial)
            if alias:
                aliases[serial] = alias
        self.result_aliases = aliases
        self.accept()


class DeviceSettingsDialog(QDialog):
    """Read and change editable settings on the DewK 1620.

    "Read from device" opens the port and pulls the current settings; the tech
    edits them and "Write to device" pushes only what changed, after confirming.
    Every device operation goes through Query and is wrapped so a comms failure
    is reported (and a wedged port can be reset) instead of crashing.

    NOTE: the underlying SCPI write commands (Query.CMD) should be validated
    against the instrument manual before relying on them in production.
    """

    def __init__(self, parent=None, port=""):
        super().__init__(parent)
        self._port = port
        self._loaded = None  # settings dict last read from the device
        self.setWindowTitle("Device settings")
        self.setMinimumWidth(380)

        layout = QVBoxLayout(self)
        hint = QLabel(
            "Read the current settings from the DewK, adjust them, then write "
            "back. Writing changes the instrument — it is confirmed first."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        form = QFormLayout()
        self.identity_label = QLabel("—")
        self.identity_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        form.addRow("Device", self.identity_label)

        self.sensor1_edit = QLineEdit()
        self.sensor2_edit = QLineEdit()
        form.addRow("Sensor 1 ID", self.sensor1_edit)
        form.addRow("Sensor 2 ID", self.sensor2_edit)

        self.interval_edit = QComboBox()
        self.interval_edit.addItem("(unchanged)", None)
        for secs in TIME_INTERVAL_LIST:
            self.interval_edit.addItem(self._interval_label(secs), secs)
        form.addRow("Logging interval", self.interval_edit)

        self.sync_clock_check = QCheckBox("Set device clock to this PC on write")
        form.addRow("", self.sync_clock_check)
        layout.addLayout(form)

        # Editing is disabled until a successful read, so a tech can't write
        # blank IDs over the device before seeing what is on it.
        self._set_editable(False)

        row = QHBoxLayout()
        read_btn = QPushButton("&Read from device")
        read_btn.clicked.connect(self._read)
        row.addWidget(read_btn)
        self.write_btn = QPushButton("&Write to device")
        self.write_btn.clicked.connect(self._write)
        self.write_btn.setEnabled(False)
        row.addWidget(self.write_btn)
        row.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.reject)
        row.addWidget(close_btn)
        layout.addLayout(row)

    @staticmethod
    def _interval_label(seconds):
        if seconds >= 3600:
            return f"{seconds // 3600} h"
        if seconds >= 60:
            return f"{seconds // 60} min"
        return f"{seconds} s"

    def _set_editable(self, on):
        self.sensor1_edit.setEnabled(on)
        self.sensor2_edit.setEnabled(on)
        self.interval_edit.setEnabled(on)
        self.sync_clock_check.setEnabled(on)

    def _read(self):
        q = None
        try:
            q = Query()
            q.connect()
            settings = q.read_device_settings()
        except DewkCommError as err:
            if is_port_open_error(str(err)):
                offer_port_reset(self, self._port, str(err))
            else:
                warning_box(self, "Read failed", str(err))
            return
        except Exception as e:
            critical_box(self, "Read error", f"Unexpected error:\n{e}")
            return
        finally:
            if q is not None:
                q.close()

        self._loaded = settings
        self.identity_label.setText(settings.get("identity") or "(no response)")
        self.sensor1_edit.setText(settings.get("sensor1_id") or "")
        self.sensor2_edit.setText(settings.get("sensor2_id") or "")
        interval = settings.get("interval")
        idx = self.interval_edit.findData(interval)
        self.interval_edit.setCurrentIndex(idx if idx >= 0 else 0)
        self._set_editable(True)
        self.write_btn.setEnabled(True)

    def _pending_changes(self):
        """List (description, action-callable-factory) for each changed field."""
        changes = []
        loaded = self._loaded or {}
        s1 = self.sensor1_edit.text().strip()
        if s1 != (loaded.get("sensor1_id") or ""):
            changes.append((f"Sensor 1 ID -> '{s1}'", ("sensor_id", 1, s1)))
        s2 = self.sensor2_edit.text().strip()
        if s2 != (loaded.get("sensor2_id") or ""):
            changes.append((f"Sensor 2 ID -> '{s2}'", ("sensor_id", 2, s2)))
        interval = self.interval_edit.currentData()
        if interval is not None and interval != loaded.get("interval"):
            changes.append((f"Interval -> {self._interval_label(interval)}",
                            ("interval", interval)))
        if self.sync_clock_check.isChecked():
            changes.append(("Set device clock to this PC", ("clock",)))
        return changes

    def _write(self):
        changes = self._pending_changes()
        if not changes:
            info_box(self, "Nothing to write", "No settings were changed.")
            return
        summary = "\n".join(f"• {desc}" for desc, _ in changes)
        answer = message_box(
            self, QMessageBox.Icon.Question, "Write settings",
            f"Write these changes to the DewK?\n\n{summary}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        q = None
        try:
            q = Query()
            q.connect()
            for _desc, action in changes:
                if action[0] == "sensor_id":
                    q.set_sensor_id(action[1], action[2])
                elif action[0] == "interval":
                    q.set_interval(action[1])
                elif action[0] == "clock":
                    q.sync_clock()
        except DewkCommError as err:
            if is_port_open_error(str(err)):
                offer_port_reset(self, self._port, str(err))
            else:
                warning_box(self, "Write failed", str(err))
            return
        except Exception as e:
            critical_box(self, "Write error", f"Unexpected error:\n{e}")
            return
        finally:
            if q is not None:
                q.close()

        info_box(self, "Settings written",
                 "The changes were sent to the DewK. Use “Read from device” to "
                 "confirm they took effect.")
        self._read()


class FilterProfileDialog(QDialog):
    """Create, edit and delete named OOT filter profiles.

    Profiles are the tolerance bands techs apply from the Filters menu / button
    bar. This dialog is the single place to manage them; it persists via
    dewkFilters.save_profiles when accepted.
    """

    def __init__(self, profiles, default_unit="F", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Manage filter profiles")
        self.setMinimumSize(520, 340)
        self._default_unit = default_unit
        # Work on a copy so Cancel discards edits.
        self._profiles = [FilterProfile(**vars(p)) for p in profiles]

        layout = QHBoxLayout(self)

        # Left: the profile list.
        left = QVBoxLayout()
        left.addWidget(QLabel("Profiles"))
        self.list_widget = QListWidget()
        self.list_widget.currentRowChanged.connect(self._on_select)
        left.addWidget(self.list_widget)
        list_btns = QHBoxLayout()
        add_btn = QPushButton("Add")
        add_btn.clicked.connect(self._add)
        del_btn = QPushButton("Delete")
        del_btn.clicked.connect(self._delete)
        list_btns.addWidget(add_btn)
        list_btns.addWidget(del_btn)
        left.addLayout(list_btns)
        layout.addLayout(left, 1)

        # Right: the editor for the selected profile.
        right = QVBoxLayout()
        form = QFormLayout()
        self.name_edit = QLineEdit()
        form.addRow("Name", self.name_edit)

        self.unit_edit = QComboBox()
        self.unit_edit.addItems(["F", "C"])
        form.addRow("Limit unit", self.unit_edit)

        self.temp_enabled = QCheckBox("Temperature band")
        form.addRow(self.temp_enabled)
        self.temp_min = QLineEdit()
        self.temp_min.setPlaceholderText("min")
        self.temp_max = QLineEdit()
        self.temp_max.setPlaceholderText("max")
        temp_row = QHBoxLayout()
        temp_row.addWidget(self.temp_min)
        temp_row.addWidget(self.temp_max)
        form.addRow("Temp min/max", self._wrap(temp_row))

        self.hum_enabled = QCheckBox("Humidity band")
        form.addRow(self.hum_enabled)
        self.hum_min = QLineEdit()
        self.hum_min.setPlaceholderText("min")
        self.hum_max = QLineEdit()
        self.hum_max.setPlaceholderText("max")
        hum_row = QHBoxLayout()
        hum_row.addWidget(self.hum_min)
        hum_row.addWidget(self.hum_max)
        form.addRow("Humidity min/max", self._wrap(hum_row))
        right.addLayout(form)
        right.addStretch(1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._save_and_close)
        buttons.rejected.connect(self.reject)
        right.addWidget(buttons)
        layout.addLayout(right, 2)

        self._editor_widgets = [
            self.name_edit, self.unit_edit, self.temp_enabled, self.temp_min,
            self.temp_max, self.hum_enabled, self.hum_min, self.hum_max,
        ]
        self._current_index = -1
        self._refresh_list()
        if self._profiles:
            self.list_widget.setCurrentRow(0)
        else:
            self._set_editor_enabled(False)

    @staticmethod
    def _wrap(inner_layout):
        w = QWidget()
        w.setLayout(inner_layout)
        return w

    def _set_editor_enabled(self, on):
        for w in self._editor_widgets:
            w.setEnabled(on)

    def _refresh_list(self, row=None):
        # clear() drops the current row, so restore it (silently) afterwards;
        # otherwise currentRow() reads -1 and Delete has nothing to act on.
        if row is None:
            row = self.list_widget.currentRow()
        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        for p in self._profiles:
            self.list_widget.addItem(p.name or "(unnamed)")
        if 0 <= row < self.list_widget.count():
            self.list_widget.setCurrentRow(row)
        self.list_widget.blockSignals(False)

    @staticmethod
    def _num(text):
        text = text.strip()
        return float(text) if text else None

    def _commit_editor(self):
        """Copy the editor fields back into the currently selected profile."""
        if not (0 <= self._current_index < len(self._profiles)):
            return
        p = self._profiles[self._current_index]
        p.name = self.name_edit.text().strip()
        p.unit = self.unit_edit.currentText()
        p.temp_enabled = self.temp_enabled.isChecked()
        p.hum_enabled = self.hum_enabled.isChecked()
        try:
            p.temp_min = self._num(self.temp_min.text())
            p.temp_max = self._num(self.temp_max.text())
            p.hum_min = self._num(self.hum_min.text())
            p.hum_max = self._num(self.hum_max.text())
        except ValueError:
            # Leave prior numeric values; validation on save will catch bad input.
            pass

    def _load_editor(self, index):
        p = self._profiles[index]
        self.name_edit.setText(p.name)
        self.unit_edit.setCurrentText(p.unit)
        self.temp_enabled.setChecked(p.temp_enabled)
        self.temp_min.setText("" if p.temp_min is None else str(p.temp_min))
        self.temp_max.setText("" if p.temp_max is None else str(p.temp_max))
        self.hum_enabled.setChecked(p.hum_enabled)
        self.hum_min.setText("" if p.hum_min is None else str(p.hum_min))
        self.hum_max.setText("" if p.hum_max is None else str(p.hum_max))

    def _on_select(self, index):
        # Persist edits to the profile we are leaving before showing the new one.
        self._commit_editor()
        self._refresh_list(index)
        self._current_index = index
        if 0 <= index < len(self._profiles):
            self._set_editor_enabled(True)
            self._load_editor(index)
        else:
            self._set_editor_enabled(False)

    def _add(self):
        self._commit_editor()
        self._profiles.append(FilterProfile(name="New profile", unit=self._default_unit))
        self._refresh_list()
        self.list_widget.setCurrentRow(len(self._profiles) - 1)

    def _delete(self):
        idx = self._current_index
        if not (0 <= idx < len(self._profiles)):
            return
        del self._profiles[idx]
        # Drop the editor's link to the deleted profile so nothing is committed back.
        self._current_index = -1
        new_row = min(idx, len(self._profiles) - 1)
        self._refresh_list(new_row)
        # Load directly: the restored row may equal the old one, so
        # currentRowChanged would not fire.
        self._on_select(new_row)

    def _save_and_close(self):
        self._commit_editor()
        names = set()
        for p in self._profiles:
            try:
                p.validate()
            except ValueError as e:
                warning_box(self, "Invalid profile", f"'{p.name or '(unnamed)'}': {e}")
                return
            if p.name in names:
                warning_box(self, "Duplicate name",
                            f"More than one profile is named '{p.name}'.")
                return
            names.add(p.name)
        self.result_profiles = self._profiles
        self.accept()


class CauseRulesDialog(QDialog):
    """Edit the rules that attribute a real-world reason to each event.

    A validated JSON editor rather than a form: the conditions are a small,
    open-ended set that a technician will want to reorder and duplicate freely,
    and JSON keeps every one of them reachable without a widget per field.
    "Check" and Save both parse, so a typo can't silently disable the rules.
    """

    def __init__(self, rules, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Cause rules")
        self.setMinimumSize(640, 520)
        self.result_rules = list(rules)
        self._build_ui(rules)

    def _build_ui(self, rules):
        layout = QVBoxLayout(self)

        hint = QLabel(
            "Rules are checked <b>top to bottom and the first match wins</b>, so "
            "put the specific ones first. Omit a condition (or set it to "
            "<code>null</code>) to ignore it.<br>"
            "<code>event_types</code>: “Temp OOT”, “Humidity OOT”, “Gap”, "
            "“No sensor” · <code>direction</code>: “high”/“low” · "
            "<code>weekdays</code>: 0=Mon…6=Sun · <code>months</code>: 1–12 · "
            "<code>start_hour_from/to</code>: 0–24, wraps past midnight."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.editor = QPlainTextEdit()
        self.editor.setPlainText(dewkCauses.rules_to_json(rules))
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self.editor.setFont(font)
        layout.addWidget(self.editor)

        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        row = QHBoxLayout()
        check_btn = QPushButton("&Check")
        check_btn.setToolTip("Parse the rules without saving.")
        check_btn.clicked.connect(self._check)
        restore_btn = QPushButton("Restore &defaults")
        restore_btn.clicked.connect(self._restore_defaults)
        row.addWidget(check_btn)
        row.addWidget(restore_btn)
        row.addStretch(1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        row.addWidget(buttons)
        layout.addLayout(row)

    def _parse(self):
        return dewkCauses.rules_from_json(self.editor.toPlainText())

    def _check(self):
        try:
            rules = self._parse()
        except ValueError as e:
            self.status.setText(f"<span style='color:#ef5350;'>{e}</span>")
            return None
        self.status.setText(
            f"<span style='color:#070;'>OK — {len(rules)} rule(s).</span>")
        return rules

    def _restore_defaults(self):
        self.editor.setPlainText(dewkCauses.rules_to_json(dewkCauses.DEFAULT_RULES))
        self.status.setText("Shipped defaults loaded — Save to keep them.")

    def _save(self):
        rules = self._check()
        if rules is None:
            return
        self.result_rules = rules
        self.accept()


class AskAIDialog(QDialog):
    """Copy a compact question out to an AI assistant, paste the answer back.

    Events are grouped before they leave (see dewkCauses.to_ai_payload), so a
    year of near-identical overnight excursions costs one line rather than
    thousands — that grouping is the whole point of the round trip being cheap.

    Supports two paths:
      1. Ask Ollama — sends the payload to a local LLM, auto-fills the reply.
      2. Copy / paste — manual fallback for any external AI assistant.
    """

    def __init__(self, payload, event_count, patterns=None, weather=None,
                 ollama_host=DEFAULT_HOST, ollama_model=DEFAULT_MODEL,
                 parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ask an AI for causes")
        self.setMinimumSize(720, 780)
        self.result_response = None
        self._payload = payload
        self._payload_text = dewkCauses.payload_to_text(payload)
        self._patterns = patterns or []
        self._weather = weather or {}          # FIX: was missing
        self._ollama_host = ollama_host
        self._ollama_model = ollama_model
        self._worker = None
        self._ai_patterns = []
        self.result_patterns = []
        self._build_ui(payload, event_count)   # FIX: was never called

    # ---- UI ----------------------------------------------------------------
    def _build_ui(self, payload, event_count):
        layout = QVBoxLayout(self)

        groups = len(payload.get("groups", []))
        summary = QLabel(
            f"<b>{event_count} unexplained event(s)</b> collapsed into "
            f"<b>{groups} pattern(s)</b>. Ask Ollama below, or copy the "
            f"question into any AI assistant, then paste its reply back here."
        )
        summary.setWordWrap(True)
        layout.addWidget(summary)

        # Detected patterns summary
        if self._patterns:
            pat_text = "<b>Detected patterns:</b><ul>"
            for p in self._patterns[:8]:
                pat_text += (f"<li>{p['description']} "
                             f"(confidence: {p['confidence']:.0%})</li>")
            pat_text += "</ul>"
            pat_label = QLabel(pat_text)
            pat_label.setWordWrap(True)
            pat_label.setStyleSheet(
                "background: #1a2837; color: #aaccdd; padding: 6px; border-radius: 4px; border: 1px solid #2a4055;")
            layout.addWidget(pat_label)

        # AI-detected patterns (populated when Ollama returns analysis)
        self.ai_patterns_label = QLabel("")
        self.ai_patterns_label.setWordWrap(True)
        self.ai_patterns_label.setStyleSheet(
            "background: #1a2e1a; color: #88cc88; padding: 6px; border-radius: 4px; border: 1px solid #2a4a2a;")
        self.ai_patterns_label.setVisible(False)
        layout.addWidget(self.ai_patterns_label)

        # Weather summary  (FIX: .pop → .get so caller's dict isn't mutated)
        if self._weather:
            place = self._weather.get("_place", "")
            wx_days = {k: v for k, v in self._weather.items()
                       if not k.startswith("_")}
            extreme_days = [d for d, w in wx_days.items() if "EXTREME" in w]
            wx_text = f"<b>Weather for {place}</b> ({len(wx_days)} days"
            if extreme_days:
                wx_text += f", {len(extreme_days)} with extreme conditions"
            wx_text += "):<ul>"
            for date in sorted(wx_days)[:10]:
                wx_text += f"<li>{date}: {wx_days[date]}</li>"
            if len(wx_days) > 10:
                wx_text += f"<li>...and {len(wx_days) - 10} more days</li>"
            wx_text += "</ul>"
            wx_label = QLabel(wx_text)
            wx_label.setWordWrap(True)
            wx_label.setStyleSheet(
                "background: #2e2818; color: #d4c896; padding: 6px; border-radius: 4px; border: 1px solid #4a4030;")
            layout.addWidget(wx_label)

        # ---- Ollama controls ----
        ollama_row = QHBoxLayout()

        ollama_row.addWidget(QLabel("Model:"))
        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.setMinimumWidth(180)
        # Seed with the configured default, then probe for the real list
        self.model_combo.addItem(self._ollama_model)
        self._refresh_models()
        self.model_combo.setCurrentText(self._ollama_model)
        ollama_row.addWidget(self.model_combo, 1)

        refresh_btn = QPushButton("⟳")
        refresh_btn.setFixedWidth(32)
        refresh_btn.setToolTip("Refresh model list")
        refresh_btn.clicked.connect(self._refresh_models)
        ollama_row.addWidget(refresh_btn)

        self.ask_btn = QPushButton("Ask Ollama")
        self.ask_btn.clicked.connect(self._on_ask_ollama)
        ollama_row.addWidget(self.ask_btn)

        layout.addLayout(ollama_row)

        self.ollama_status = QLabel("")
        self.ollama_status.setWordWrap(True)
        layout.addWidget(self.ollama_status)

        layout.addWidget(QLabel(
            "<b>1. Copy this</b> (or use Ask Ollama above)"))
        self.request = QPlainTextEdit()
        self.request.setPlainText(self._payload_text)
        self.request.setReadOnly(True)
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self.request.setFont(font)
        layout.addWidget(self.request, 3)

        copy_row = QHBoxLayout()
        copy_btn = QPushButton("&Copy question to clipboard")
        copy_btn.clicked.connect(self._copy)
        self.copy_note = QLabel("")
        self.copy_note.setStyleSheet("color: #4caf50;")
        copy_row.addWidget(copy_btn)
        copy_row.addWidget(self.copy_note)
        copy_row.addStretch(1)
        layout.addLayout(copy_row)

        layout.addWidget(QLabel(
            "<b>2. Review the reply</b> (auto-filled by Ollama or pasted)"))
        self.response = QPlainTextEdit()
        self.response.setPlaceholderText(
            '{"g1": "Overnight ECU setback during cold snap", '
            '"g2": "Dehumidifier service missed"}')
        self.response.setFont(font)
        layout.addWidget(self.response, 2)

        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Apply
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(
            QDialogButtonBox.StandardButton.Apply
        ).clicked.connect(self._apply)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # ---- Ollama -------------------------------------------------------------
    def _refresh_models(self):
        """Re-query Ollama for installed models, repopulate the combo."""
        models = list_models(self._ollama_host, timeout=4)
        current = self.model_combo.currentText()
        self.model_combo.clear()
        if models:
            for m in models:
                self.model_combo.addItem(m)
        else:
            self.model_combo.addItem(DEFAULT_MODEL)
        # Restore selection (or keep default if the saved one isn't installed)
        if current and self.model_combo.findText(current) >= 0:
            self.model_combo.setCurrentText(current)
        elif models:
            self.model_combo.setCurrentText(models[0])
        else:
            self.model_combo.setCurrentText(DEFAULT_MODEL)

    def _on_ask_ollama(self):
        """Kick off inference on a background thread."""
        if self._worker is not None and self._worker.isRunning():
            return  # already in flight

        model = self.model_combo.currentText().strip() or DEFAULT_MODEL
        self._ollama_model = model  # remember for config save on close

        self.ask_btn.setEnabled(False)
        self.ollama_status.setText(
            f"<i>Asking {model}… (this can take a few seconds)</i>")
        self.ollama_status.setStyleSheet("color: #999;")

        self._worker = AnalysisWorker(
            self._payload, model=model, host=self._ollama_host,
            parent=self,
        )
        self._worker.analysis_finished.connect(self._on_ollama_analysis)
        self._worker.error.connect(self._on_ollama_error)
        self._worker.start()

    def _on_ollama_analysis(self, patterns, causes):
        """Display AI patterns, fill response box, re-enable button."""
        self._ai_patterns = patterns
        self.result_patterns = patterns
        # Show AI-detected patterns alongside the local ones
        if patterns:
            pat_text = "<b>AI-detected patterns:</b><ul>"
            for p in patterns[:8]:
                pat_text += (f"<li>{p['description']} "
                             f"(confidence: {p['confidence']:.0%})</li>")
            pat_text += "</ul>"
            self.ai_patterns_label.setText(pat_text)
            self.ai_patterns_label.setVisible(True)
        # Fill response box with causes JSON for review/editing
        self.response.setPlainText(
            json.dumps(causes, indent=2, ensure_ascii=False))
        self.ollama_status.setText("✓ Ollama replied — review above, then Apply.")
        self.ollama_status.setStyleSheet("color: #4caf50;")
        self.ask_btn.setEnabled(True)

    def _on_ollama_error(self, message):
        """Show the error, keep the manual paste path open."""
        self.ollama_status.setText(
            f"<span style='color:#ef5350;'>⚠ {message}</span><br>"
            "<i>You can still copy the question and paste a reply manually.</i>")
        self.ask_btn.setEnabled(True)

    # ---- properties ---------------------------------------------------------
    @property
    def ollama_model(self):
        """The model the user selected — caller saves this to config.ini."""
        return self.model_combo.currentText().strip() if self.model_combo else ""

    @property
    def ollama_host(self):
        return self._ollama_host

    # ---- unchanged originals ------------------------------------------------
    def _copy(self):
        QApplication.clipboard().setText(self._payload_text)
        self.copy_note.setText("Copied ✓")

    def _apply(self):
        try:
            patterns, causes = dewkCauses.parse_ai_analysis(
                self.response.toPlainText())
        except ValueError as e:
            self.status.setText(f"<span style='color:#ef5350;'>{e}</span>")
            return
        self.result_response = causes
        self.result_patterns = patterns or self._ai_patterns
        self.accept()


class CollapsibleSection(QWidget):
    """One spoiler/accordion help topic: a clickable header that shows or hides
    its rich-text body.

    Topics start collapsed so the Help window stays scannable; the tech expands
    only the topic they need (or the search box expands the matches for them).
    """

    def __init__(self, title, body_html, parent=None):
        super().__init__(parent)
        self.title = title
        self._body_html = body_html

        self.toggle = QToolButton()
        self.toggle.setText(title)
        self.toggle.setCheckable(True)
        self.toggle.setChecked(False)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.toggle.setStyleSheet(
            "QToolButton { border: none; font-weight: bold; text-align: left; padding: 4px; }"
        )
        self.toggle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.toggle.toggled.connect(self._on_toggled)

        self.body = QLabel(body_html)
        self.body.setWordWrap(True)
        self.body.setTextFormat(Qt.TextFormat.RichText)
        self.body.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.body.setOpenExternalLinks(True)
        self.body.setContentsMargins(22, 0, 8, 8)
        self.body.setVisible(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.toggle)
        layout.addWidget(self.body)

    def _on_toggled(self, checked):
        self.toggle.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)
        self.body.setVisible(checked)

    def set_expanded(self, expanded):
        self.toggle.setChecked(expanded)

    def plain_text(self):
        """Title + tag-stripped body, lower-cased, for keyword searching."""
        doc = QTextDocument()
        doc.setHtml(self._body_html)
        return (self.title + " " + doc.toPlainText()).lower()


class HelpDialog(QDialog):
    """Searchable, spoiler-style help for using Dewk.

    A search box at the top filters topics by title and body text and expands
    the matches; clearing it collapses everything back to the topic list.

    Formatting notation used throughout the topics (also documented in the
    "How to read these instructions" topic):
        [BRACKETS]      press the matching hard button on the DewK front panel.
        italics         an on-screen menu option; move to it with the arrow keys.
        Setting = value a value you change in place with the arrow keys.
    """

    TOPICS = [
        ("What this program is for", """
            <p><b>Dewk</b> is the database manager for the
            environmental data (temperature and humidity) logged by the
            Fluke&nbsp;DewK&nbsp;1620A thermohygrometers in the workspaces.</p>
            <p>Its job is to <b>back up, sort, and store</b> the readings pulled
            from the DewKs so they live in one searchable database instead of
            only on each instrument.</p>
            <p><b>Why it helps:</b> reviewing a whole year of logs by hand means
            reading them line by line to find every out-of-tolerance (OOT)
            moment. Dewk pulls the readings once and finds the OOT periods for
            you, and it surfaces gaps in the record &mdash; so you can also catch
            days a tech missed while logging manually.</p>
        """),
        ("How to read these instructions (formatting key)", """
            <p>The setup steps below use a shorthand:</p>
            <ul>
              <li><b>[BRACKETS]</b> &mdash; press the matching <b>hard button</b>
                  on the DewK's front panel, e.g. <b>[ENTER]</b> or
                  <b>[MENU]</b>.</li>
              <li><i>Italics</i> &mdash; an on-screen <b>menu option</b>; move to
                  it with the <b>arrow</b> hard keys.</li>
              <li><code>Setting&nbsp;=&nbsp;value</code> &mdash; a setting you can
                  <b>change in place</b> using the arrow keys before you confirm
                  it with <b>[ENTER]</b>.</li>
            </ul>
        """),
        ("Establishing a serial connection (PC side)", """
            <ol>
              <li>Connect the DewK to this PC with the RS-232 serial cable (or a
                  USB-to-serial adapter).</li>
              <li>Open <b>Settings &rarr; Comms</b>.</li>
              <li>Choose the <b>COM port</b> the DewK is on from the port list.
                  Leave <code>Baud&nbsp;=&nbsp;9600</code> unless you changed it on
                  the instrument &mdash; the two must match.</li>
              <li>Click <b>Test connection</b> to confirm the DewK answers, then
                  <b>Save</b>.</li>
              <li>If the port is stuck or reported "in use" after a failed
                  transfer, use <b>Settings &rarr; Reset serial port</b>, then try
                  again.</li>
            </ol>
            <p style="color:#b00;"><b>&#9888; While data is transferring, do not
            touch or unplug the serial cable.</b> A severed connection mid-dump
            loses the transfer. The red status-bar warning is shown the whole
            time a transfer is running.</p>
        """),
        ("Setting up the DewK to send data", """
            <p>On the DewK's front panel:</p>
            <p style="margin-left:8px;">
              <b>[MENU]</b> &rarr; <i>System</i> <b>[ENTER]</b> &rarr;
              <i>COMM Setting</i> <b>[ENTER]</b> &rarr;
              <code>Port&nbsp;=&nbsp;Serial</code> <b>[ENTER]</b> &rarr;
              <code>Baud&nbsp;=&nbsp;9600</code> <b>[ENTER]</b> &rarr;
              <code>LF&nbsp;=&nbsp;ON</code> <b>[ENTER]</b> &rarr;
              keep pressing <b>[ENTER]</b> to accept the remaining settings until
              the menu exits.
            </p>
            <p>The DewK's <code>Baud</code> must match the <b>Baud</b> set in
            Comms (9600).</p>
        """),
        ("Retrieving data from the DewK", """
            <ol>
              <li>Set the <b>start</b> and <b>stop</b> dates for the range you
                  want to pull.</li>
              <li>Click <b>Retrieve from DewK</b>.</li>
              <li>The status bar shows the download progress, then verifying,
                  interpreting, and storing. Keep hands off the cable until it
                  finishes.</li>
            </ol>
            <p>New readings are added to the database. Re-pulling a range that
            overlaps data you already have is safe &mdash; duplicate readings are
            ignored, so nothing is doubled up.</p>
        """),
        ("Viewing stored readings", """
            <ol>
              <li>Set the <b>start</b> and <b>stop</b> dates, and optionally a
                  <b>Sensor ID</b> or <b>Serial number</b> filter.</li>
              <li>Click <b>View from database</b> to list every reading in that
                  range.</li>
              <li>Use the <b>&deg;F / &deg;C</b> toggle to switch temperature
                  units; the table re-renders in place.</li>
            </ol>
            <p>This reads only from the database, so no serial connection is
            needed.</p>
        """),
        ("Finding out-of-tolerance (OOT) events", """
            <ol>
              <li>Set the <b>date range</b> and, if needed, the sensor
                  filters.</li>
              <li>Create a <b>filter profile</b> with temperature and/or humidity
                  limits under <b>Filters &rarr; Manage profiles</b>, then apply
                  it from the <b>Filters</b> menu.</li>
              <li>The event table lists only the periods that went out of
                  tolerance (plus gaps in the record).</li>
            </ol>
            <p>Dewk lists only the periods that went out of tolerance (plus gaps
            in the record) instead of every reading &mdash; so you review a year
            of logs without scanning line by line, and spot missed manual
            entries.</p>
        """),
        ("Exporting the out-of-tolerance (OOT) report", """
            <ol>
              <li>Set the <b>date range</b> and any sensor filters.</li>
              <li>Apply a <b>filter profile</b> (its temperature/humidity limits
                  set the tolerances) from the <b>Filters</b> menu, or leave it
                  and you will be asked which profile to use.</li>
              <li>Open <b>File &rarr; Export &rarr; Out-of-tolerance
                  report&hellip;</b>. Type the <b>Area</b> into the header field;
                  the preview updates live.</li>
              <li>From the preview, <b>Print</b>, <b>Save as Excel</b>, or
                  <b>Save as PDF</b> the out-of-tolerance deviation chart, or
                  <b>Print a blank template</b> to fill in by hand.</li>
            </ol>
            <p>For an empty form without pulling data, use
            <b>File &rarr; Export &rarr; Blank OOT report template&hellip;</b>.</p>
        """),
        ("Backing up and restoring the database", """
            <p>The database file currently in use is shown and set in
            <b>Settings &rarr; Comms</b> (the <b>Database file</b>
            field).</p>
            <ul>
              <li><b>File &rarr; Back up database</b> writes a single, consistent
                  copy of the database that you can save to external media
                  (network share, USB drive, etc.). Keep regular backups off this
                  machine.</li>
              <li><b>File &rarr; Restore database</b> replaces the current
                  database with a backup you pick. You are asked to confirm first,
                  because this overwrites the live data.</li>
            </ul>
        """),
        ("Settings and Comms", """
            <p><b>Settings &rarr; Comms</b> holds:</p>
            <ul>
              <li>the <b>database file</b> in use;</li>
              <li>the default <b>temperature unit</b> (&deg;F or &deg;C);</li>
              <li>the report header <b>shop id</b> and <b>limits reference</b>
                  (left blank, the chart prints the placeholders
                  <code>&lt;SHOP_ID&gt;</code> and
                  <code>&lt;LIMITS_REFERENCE&gt;</code>);</li>
              <li>all <b>serial parameters</b> &mdash; port, baud, parity, byte
                  size, stop bits, timeout, and flow control.</li>
            </ul>
            <p>Use <b>Test connection</b> to confirm the DewK responds with the
            values on screen before you Save.</p>
        """),
        ("Getting help / contact", """
            <p>For help with this software or the DewK setup, contact:</p>
            <p style="margin-left:8px;">
              <b>Author:</b> Ansedar<br>
              <b>Email:</b>
              <a href="mailto:Ansedar331@gmail.com">Ansedar331@gmail.com</a>
            </p>
        """),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Dewk Help")
        self.resize(660, 580)
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)

        self.search = QLineEdit()
        self.search.setPlaceholderText(
            "Search help (e.g. serial, backup, tolerance, baud)…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._on_search)
        layout.addWidget(self.search)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        container = QWidget()
        self._sections_layout = QVBoxLayout(container)
        self._sections_layout.setContentsMargins(4, 4, 4, 4)
        self._sections_layout.setSpacing(2)

        self.sections = []
        for title, body in self.TOPICS:
            section = CollapsibleSection(title, body)
            self.sections.append(section)
            self._sections_layout.addWidget(section)
        self._sections_layout.addStretch(1)

        scroll.setWidget(container)
        layout.addWidget(scroll, 1)

        self._no_match = QLabel("No topics match your search.")
        self._no_match.setStyleSheet("color: gray; padding: 4px;")
        self._no_match.setVisible(False)
        layout.addWidget(self._no_match)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)

    def _on_search(self, text):
        """Filter topics by keyword: show and expand matches, hide the rest.

        With an empty box every topic is visible and collapsed again.
        """
        query = text.strip().lower()
        any_visible = False
        for section in self.sections:
            if not query:
                section.setVisible(True)
                section.set_expanded(False)
                any_visible = True
            else:
                match = query in section.plain_text()
                section.setVisible(match)
                section.set_expanded(match)
                any_visible = any_visible or match
        self._no_match.setVisible(bool(query) and not any_visible)


class ExportDialog(QDialog):
    """Preview the OOT deviation-chart report and print / save it.

    The layout comes from dewkReport (one HTML builder feeds the preview, the
    printer, and the PDF; a separate xlsxwriter path produces the .xlsx), so all
    four outputs match. The tech types the AREA into the header field and the
    preview updates live.
    """

    # Rows in a printed blank template (roughly one page to fill in by hand).
    BLANK_TEMPLATE_ROWS = 40

    def __init__(self, meta, rows, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Export out-of-tolerance report")
        self.resize(820, 620)
        self._meta = meta
        self._rows = rows
        self._build_ui()
        self._refresh_preview()

    def _build_ui(self):
        layout = QVBoxLayout(self)

        area_row = QHBoxLayout()
        area_row.addWidget(QLabel("Area:"))
        self.area_edit = QLineEdit(self._meta.area)
        self.area_edit.setPlaceholderText("Workspace / area name for the header")
        self.area_edit.textChanged.connect(self._on_area_changed)
        area_row.addWidget(self.area_edit, 1)
        layout.addLayout(area_row)

        self.preview = QTextBrowser()
        layout.addWidget(self.preview, 1)

        if not self._rows:
            note = QLabel("No readings were out of tolerance for this range — "
                          "you can still print a blank template to fill in.")
            note.setStyleSheet("color: gray;")
            note.setWordWrap(True)
            layout.addWidget(note)

        btn_row = QHBoxLayout()
        self.print_btn = QPushButton("Print…")
        self.print_btn.clicked.connect(self._print_report)
        self.excel_btn = QPushButton("Save as Excel…")
        self.excel_btn.clicked.connect(self._save_excel)
        self.pdf_btn = QPushButton("Save as PDF…")
        self.pdf_btn.clicked.connect(self._save_pdf)
        self.blank_btn = QPushButton("Print blank template…")
        self.blank_btn.clicked.connect(self._print_blank)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.reject)

        for b in (self.print_btn, self.excel_btn, self.pdf_btn, self.blank_btn):
            btn_row.addWidget(b)
        btn_row.addStretch(1)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        # The data outputs need at least one OOT row; the blank template does not.
        have_rows = bool(self._rows)
        for b in (self.print_btn, self.excel_btn, self.pdf_btn):
            b.setEnabled(have_rows)

    # ---- preview -----------------------------------------------------------
    def _on_area_changed(self, text):
        self._meta.area = text
        self._refresh_preview()

    def _refresh_preview(self):
        self.preview.setHtml(build_report_html(self._meta, self._rows))

    def _document(self, rows, blank_rows=0):
        doc = QTextDocument()
        doc.setHtml(build_report_html(self._meta, rows, blank_rows=blank_rows))
        return doc

    # ---- outputs -----------------------------------------------------------
    def _print_document(self, doc):
        printer = QPrinter()
        dialog = QPrintDialog(printer, self)
        if dialog.exec():
            doc.print(printer)

    def _print_report(self):
        self._print_document(self._document(self._rows))

    def _print_blank(self):
        self._print_document(
            self._document([], blank_rows=self.BLANK_TEMPLATE_ROWS))

    def _save_pdf(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save report as PDF", f"{self._file_stem()}_OOT.pdf",
            "PDF files (*.pdf)")
        if not path:
            return
        try:
            printer = QPrinter()
            printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            printer.setOutputFileName(path)
            self._document(self._rows).print(printer)
        except Exception as e:
            critical_box(self, "Could not save PDF", str(e))
            return
        info_box(self, "Saved", f"PDF saved to:\n{path}")

    def _save_excel(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save report as Excel", f"{self._file_stem()}_OOT.xlsx",
            "Excel files (*.xlsx)")
        if not path:
            return
        try:
            write_report_xlsx(path, self._meta, self._rows)
        except Exception as e:
            critical_box(self, "Could not save Excel file", str(e))
            return
        info_box(self, "Saved", f"Excel file saved to:\n{path}")

    def _file_stem(self):
        """A safe file-name stem from the area (falls back to 'dewk')."""
        raw = (self._meta.area or "dewk").strip().replace(" ", "_")
        cleaned = "".join(c for c in raw if c.isalnum() or c in "._-")
        return cleaned or "dewk"


class MainWindow(QMainWindow):

    CONFIG_FILE = "config.ini"

    def __init__(self, *args, **kwargs):
        super(MainWindow, self).__init__(*args, **kwargs)
        self.database = DewkDB(self._read_db_path())
        # A worker thread can't reuse this main-thread sqlite3 connection, so it
        # opens its own DewkDB(self._db_filename); WAL mode lets them coexist.
        self._db_filename = self.database.filename
        self.dumpfilename = None
        # Active temperature unit ("F"/"C"); default Fahrenheit for the shop.
        self.temp_unit = self._read_temp_unit()
        # Which table is currently shown, so the unit toggle can re-render it,
        # and the profile whose limits produced the current events view.
        self._current_view = None
        self._active_profile = None
        # Background-job state (see _start_job). Only one job runs at a time.
        self._job_running = False
        self._job = None
        self._job_thread = None
        # Saved OOT filter profiles (may fail to load if the file is corrupt).
        self.profiles = self._load_profiles_safe()
        # Rules that attribute a real-world reason to each event, and the
        # events currently in the table (kept so a cause can be typed against
        # them without re-running the analysis).
        self.cause_rules = self._load_cause_rules_safe()
        self._current_events = []
        # The reading rows currently shown (kept so a cause can be typed or the
        # unit toggled without re-querying the DB) and the event each row belongs
        # to (None when the reading is inside no event). The table only ever
        # shows reading rows now; events live as per-row objects so the cause
        # tools work on selected readings instead of a separate events table.
        self._current_readings = []
        self._current_row_events = None
        # Which field the OOT / events reports group and filter by.
        self._report_by = "Sensor Serial"
        # {instrument serial: alias}, and whether the table shows the alias in
        # place of the instrument ID (View ▸ Show instrument aliases).
        self.instrument_aliases = self._load_instrument_aliases_safe()
        self.show_instrument_aliases = self._read_config_bool(
            "showInstrumentAliases", False)
        # Compact view: one row per OOT condition instead of one per reading.
        self.compact_view = False
        self._compact_note = ""
        self.setupUI()
        self.init_statusbar()
        self._startup_purge()

    def _load_profiles_safe(self):
        try:
            return load_profiles()
        except ValueError:
            # Non-fatal, and this runs before the status bar exists: start with
            # no profiles rather than blocking the whole app.
            return []

    def _load_instrument_aliases_safe(self):
        try:
            return self.database.get_instrument_aliases()
        except (DewkDBError, sqlite3.Error):
            return {}

    def _load_cause_rules_safe(self):
        """Load cause rules, falling back to the shipped defaults if unreadable.

        Runs before the status bar exists, so a bad file can't be reported yet;
        Causes ▸ Manage rules… shows the real error when the tech opens it.
        """
        try:
            return dewkCauses.load_rules()
        except ValueError:
            return list(dewkCauses.DEFAULT_RULES)

    def _startup_purge(self):
        """Apply the data-retention policy (purgeDays) once at startup."""
        days = self._read_config_int("purgeDays", 0)
        if days <= 0:
            return
        try:
            removed = self.database.purge_older_than(days)
        except DewkDBError as e:
            self.statusLabel.setText(f"Ready — startup purge skipped: {e}")
            return
        if removed:
            self.statusLabel.setText(
                f"Ready — purged {removed} reading(s) older than {days} day(s)")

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


    def _read_location(self):
        """Read the saved location string from config.ini (empty if unset)."""
        config = configparser.ConfigParser()
        config.optionxform = str
        try:
            config.read(self.CONFIG_FILE)
            return config.get("default", "location", fallback="").strip()
        except configparser.Error:
            return ""

    def _read_db_path(self):
        """Read the SQLite path from config.ini (default 'dewkDefaultDB.db')."""
        config = configparser.ConfigParser()
        config.optionxform = str
        try:
            config.read(self.CONFIG_FILE)
            path = config.get("default", "dbPath", fallback="").strip()
        except configparser.Error:
            path = ""
        return path or "dewkDefaultDB.db"

    def _read_config_int(self, key, fallback=0):
        config = configparser.ConfigParser()
        config.optionxform = str
        try:
            config.read(self.CONFIG_FILE)
            return int(config.get("default", key, fallback=str(fallback)).strip())
        except (configparser.Error, ValueError):
            return fallback

    def _read_config_bool(self, key, fallback=True):
        config = configparser.ConfigParser()
        config.optionxform = str
        try:
            config.read(self.CONFIG_FILE)
            raw = config.get("default", key, fallback="").strip()
        except configparser.Error:
            return fallback
        if not raw:
            return fallback
        return raw.lower() in ("1", "true", "yes", "on")

    def _write_config_value(self, key, value):
        """Persist a single [default] key using the CommsDialog writer."""
        dialog = CommsDialog(self)
        existing = dialog._read_config()
        existing[key] = value
        dialog._write_config(existing)

    def _save_location(self):
        """Persist the location field to config.ini."""
        self._write_config_value("location", self.location_edit.text().strip())

    def setupUI(self):
        self.setWindowTitle(dewkMeta.window_title())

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

        # Sensor ID / serial text boxes used to live here and were compiled into
        # the SQL query. They are gone: every column of the table now filters and
        # sorts from its own header dropdown (see dewkTableFilter), which covers
        # those two cases and every other column besides.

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

        ##      Layout: left control panel
        lr_split = QHBoxLayout()
        left_side_layout = QVBoxLayout()
        left_side_layout.addWidget(self.date_widget_start)
        left_side_layout.addWidget(self.date_widget_stop)
        left_side_layout.addWidget(retrieveData_btn)
        left_side_layout.addWidget(self.unit_toggle)
        left_side_layout.addWidget(view_db_btn)
        left_side_layout.addWidget(find_events_btn)

        # Report-by selector: choose which field the OOT and events reports
        # group and filter by.
        report_by_label = QLabel("Report by:")
        self.report_by_combo = QComboBox()
        self.report_by_combo.addItems(["Sensor Serial", "Instrument Serial",
                                        "Sensor ID"])
        self.report_by_combo.setToolTip(
            "Choose which field the OOT and events reports group and filter "
            "by: the sensor's serial, the instrument (reader) serial, or the "
            "sensor ID (nickname). Filter the table's column first to "
            "restrict the report to a specific value.")
        self.report_by_combo.setMaximumWidth(160)
        self.report_by_combo.setMinimumWidth(140)
        left_side_layout.addWidget(report_by_label)
        left_side_layout.addWidget(self.report_by_combo)
        # Location for weather context (used by Ask AI to correlate events
        # with local weather conditions). Saved to config.ini.
        location_label = QLabel("Location:")
        self.location_edit = QLineEdit(self._read_location())
        self.location_edit.setPlaceholderText("City, State / Country")
        self.location_edit.setToolTip(
            "Enter the facility location (city, state/province, country) so "
            "the AI can correlate events with local weather conditions.")
        self.location_edit.setMaximumWidth(160)
        self.location_edit.editingFinished.connect(self._save_location)
        left_side_layout.addWidget(location_label)
        left_side_layout.addWidget(self.location_edit)
        left_side_layout.addStretch(1)
        left_side_layout.setContentsMargins(0, 0, 0, 0)

        # Controls disabled while a background job runs so a second job can't be
        # launched on top of a running one (see _set_controls_enabled). The
        # _start_job guard is the real re-entrancy backstop; this is the visible
        # cue. Menu-driven jobs (Export) are covered by that guard.
        self._job_controls = [
            retrieveData_btn, view_db_btn, find_events_btn, self.unit_toggle,
            self.report_by_combo,
        ]

        ##      Layout: right side — filter-profile button bar over the table.
        # OOT profiles (Filters menu) surfaced here as one button each.
        # The table is wired once: a filter proxy sits between the view and the
        # data, and _show_table only ever swaps the proxy's *source* model, so
        # sorting and column filters survive a refresh.
        self.data_view = QTableView()
        self.model = TableModel([], self._reading_headers())
        self.proxy = ColumnFilterProxy(self)
        self.proxy.setSourceModel(self.model)
        self.data_view.setModel(self.proxy)
        self.data_view.setHorizontalHeader(FilterHeaderView(self.proxy, self.data_view))
        self.data_view.setSortingEnabled(True)
        self.data_view.horizontalHeader().setStretchLastSection(True)
        self.data_view.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        self.data_view.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu)
        self.data_view.customContextMenuRequested.connect(self._table_context_menu)
        self.proxy.filtersChanged.connect(self._refresh_row_count)

        self.filter_bar = QHBoxLayout()
        self.filter_bar.setContentsMargins(0, 0, 0, 0)
        filter_bar_widget = QWidget()
        filter_bar_widget.setLayout(self.filter_bar)

        right_side_layout = QVBoxLayout()
        right_side_layout.setContentsMargins(0, 0, 0, 0)
        right_side_layout.addWidget(filter_bar_widget)
        right_side_layout.addWidget(self.data_view)

        lr_split.addLayout(left_side_layout)
        lr_split.addLayout(right_side_layout)
        central_widget = QWidget()
        central_widget.setLayout(lr_split)
        self.setCentralWidget(central_widget)
        self._rebuild_filter_bar()

        ##      Menu bar
        menu = self.menuBar()

        # --- File: database location, backup/restore, Excel export ----------
        file_menu = menu.addMenu("&File")
        act_choose_db = QAction("&Choose database…", self)
        act_choose_db.setStatusTip("Pick or create the SQLite database this app uses.")
        act_choose_db.triggered.connect(self.chooseDatabase)
        act_backup = QAction("&Back up database…", self)
        act_backup.setStatusTip("Write a consistent copy of the database to a path of choice.")
        act_backup.triggered.connect(self.onBtnActionFileClick)
        act_restore = QAction("&Restore database…", self)
        act_restore.setStatusTip("Switch to a previously backed-up database file.")
        act_restore.triggered.connect(self.onBtnActionRestore)
        file_menu.addAction(act_choose_db)
        file_menu.addAction(act_backup)
        file_menu.addAction(act_restore)
        file_menu.addSeparator()
        export_menu = file_menu.addMenu("&Export")
        act_export_view = QAction("Current view to &Excel…", self)
        act_export_view.triggered.connect(self.exportCurrentView)
        act_export_events = QAction("&Events report…", self)
        act_export_events.setStatusTip(
            "Export the events list (Sensor ID, Serial, Ch, Event, Start, End, "
            "Duration, Cause, Detail) to Excel. Run 'Find events' first.")
        act_export_events.triggered.connect(self.exportEventsReport)
        act_export_oot = QAction("&Out-of-tolerance report…", self)
        act_export_oot.setStatusTip(
            "Preview, print or save the OOT deviation chart for the "
            "current range and filter profile.")
        act_export_oot.triggered.connect(self.exportReadings)
        act_export_blank_oot = QAction("Blank OOT report &template…", self)
        act_export_blank_oot.setStatusTip(
            "Print a blank OOT deviation chart to fill in by hand.")
        act_export_blank_oot.triggered.connect(self.exportBlankReport)
        export_menu.addAction(act_export_view)
        export_menu.addSeparator()
        export_menu.addAction(act_export_events)
        export_menu.addSeparator()
        export_menu.addAction(act_export_oot)
        export_menu.addAction(act_export_blank_oot)

        # --- Settings: Comms, device settings, port reset, purge ------
        settings_menu = menu.addMenu("&Settings")
        btn_comms = QAction("&Comms", self)
        btn_comms.triggered.connect(self.onBtnActionCommsClick)
        act_device = QAction("&Device settings…", self)
        act_device.setStatusTip("Read and change settings on the DewK 1620.")
        act_device.triggered.connect(self.deviceSettings)
        btn_reset_port = QAction("&Reset serial port", self)
        btn_reset_port.setStatusTip(
            "Re-enumerate the USB serial adapter if the port is stuck (needs admin)."
        )
        btn_reset_port.triggered.connect(self.resetSerialPort)
        act_purge = QAction("&Purge old data now…", self)
        act_purge.setStatusTip("Permanently delete readings older than a chosen age.")
        act_purge.triggered.connect(self.purgeNow)
        settings_menu.addAction(btn_comms)
        settings_menu.addAction(act_device)
        settings_menu.addAction(btn_reset_port)
        settings_menu.addSeparator()
        settings_menu.addAction(act_purge)

        # --- Filters: manage profiles + one action per saved profile --------
        self.filters_menu = menu.addMenu("Fi&lters")
        self._rebuild_filters_menu()

        # --- Causes: real-world reasons for the events found ----------------
        causes_menu = menu.addMenu("&Causes")
        act_rules = QAction("Manage &rules…", self)
        act_rules.setStatusTip(
            "Edit the rules that turn an out-of-tolerance period or gap into a "
            "real-world reason.")
        act_rules.triggered.connect(self.manageCauseRules)
        act_apply_causes = QAction("A&pply causes", self)
        act_apply_causes.setStatusTip(
            "Attribute a real-world reason to each out-of-tolerance period or "
            "gap found by the last filter / Find events.")
        act_apply_causes.triggered.connect(self.applyCauses)
        act_ai = QAction("Ask &AI…", self)
        act_ai.setStatusTip(
            "Send the events nothing has explained yet to an AI assistant, "
            "grouped so the question stays small.")
        act_ai.triggered.connect(self.askAI)
        act_clear_causes = QAction("&Clear stored causes…", self)
        act_clear_causes.setStatusTip(
            "Forget every cause typed by hand or applied from an AI reply.")
        act_clear_causes.triggered.connect(self.clearStoredCauses)
        causes_menu.addAction(act_apply_causes)
        causes_menu.addAction(act_rules)
        causes_menu.addAction(act_ai)
        causes_menu.addSeparator()
        causes_menu.addAction(act_clear_causes)

        # --- View: sensor roster --------------------------------------------
        view_menu = menu.addMenu("&View")
        act_sensors = QAction("&Known sensors…", self)
        act_sensors.triggered.connect(self.knownSensors)
        view_menu.addAction(act_sensors)
        act_aliases = QAction("&Instrument aliases…", self)
        act_aliases.setStatusTip(
            "Give each instrument a nickname to show instead of its ID.")
        act_aliases.triggered.connect(self.manageInstrumentAliases)
        view_menu.addAction(act_aliases)
        self.act_show_aliases = QAction("&Show instrument aliases", self)
        self.act_show_aliases.setCheckable(True)
        self.act_show_aliases.setChecked(self.show_instrument_aliases)
        self.act_show_aliases.setStatusTip(
            "Show each instrument's alias in the table instead of its ID.")
        self.act_show_aliases.toggled.connect(self.toggleInstrumentAliases)
        view_menu.addAction(self.act_show_aliases)

        btn_about = QAction("&About", self)
        btn_about.triggered.connect(self.about)
        btn_help = QAction("&Help", self)
        btn_help.triggered.connect(self.help)
        menu.addAction(btn_about)
        menu.addAction(btn_help)

    def init_statusbar(self):
        self.progress_bar = QProgressBar()
        self.progress_bar.setGeometry(0, 0, 10, 15)
        self.statusLabel = QLabel("Ready")
        # Red warning shown only while the serial link is live (Retrieve): a
        # premature unplug severs the transfer and can wedge the port. Hidden
        # otherwise so it doesn't cry wolf during DB-only View/Find/Export jobs.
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
    def onBtnActionFileClick(self, checked=False):
        """Back up database — write a consistent copy to a chosen path."""
        suggested = f"{Path(self.database.filename).stem}-backup-" \
                    f"{DewkDB.todaysdate()}.db"
        path, _ = QFileDialog.getSaveFileName(
            self, "Back up database", suggested, "SQLite database (*.db)")
        if not path:
            return
        try:
            dest = self.database.backup(path)
        except DewkDBError as e:
            critical_box(self, "Backup failed", str(e))
            return
        info_box(self, "Backup complete", f"Database backed up to:\n{dest}")

    def chooseDatabase(self, checked=False):
        """Pick or create the SQLite database this app uses; persist the choice."""
        path, _ = QFileDialog.getSaveFileName(
            self, "Choose database", self.database.filename,
            "SQLite database (*.db)",
            options=QFileDialog.Option.DontConfirmOverwrite)
        if not path:
            return
        self._reopen_database(path)

    def _reopen_database(self, path):
        """Switch the active database to `path`, persist it, and refresh."""
        try:
            new_db = DewkDB(path)
        except DewkDBError as e:
            critical_box(self, "Cannot open database", str(e))
            return
        try:
            self.database.close()
        except Exception:
            pass
        self.database = new_db
        self._write_config_value("dbPath", path)
        self.statusLabel.setText(f"Ready — database: {path}")
        # Show the new DB's contents if a readings view was up.
        if self._current_view == "readings":
            self.viewDBBtn()

    def onBtnActionCommsClick(self, c):
        # Edit config.ini (COM port, baud, parity, timeout, flow control) and
        # test the DewK connection from within the GUI. config.ini is git-ignored
        # because it is machine-specific, so each tech configures their serial
        # settings here rather than editing the file by hand.
        # TODO (later): also expose DB path/filename and DewK device settings
        # (sensor nicknames, reader options) via serialized messages to the 1620.
        dialog = CommsDialog(self)
        if dialog.exec():
            # Adopt the (possibly changed) default unit and re-render.
            new_unit = self._read_temp_unit()
            if new_unit != self.temp_unit:
                self.temp_unit = new_unit
                self._refresh_unit_toggle()
                self._rerender_current_view()

    def onBtnActionRestore(self, checked=False):
        """Restore — point the app at a previously backed-up database file."""
        path, _ = QFileDialog.getOpenFileName(
            self, "Restore database", "", "SQLite database (*.db)")
        if not path:
            return
        answer = message_box(
            self, QMessageBox.Icon.Question, "Restore database",
            f"Use this file as the active database?\n\n{path}\n\n"
            "The current database file is left untouched; the app simply "
            "switches to the selected one.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._reopen_database(path)

    def resetSerialPort(self, c=None):
        # Recover the saved port when it's wedged (e.g. after a failed run left
        # the CH340 driver faulted). Offer_port_reset handles the empty-port case.
        offer_port_reset(self, self._read_port())

    # ---- export ------------------------------------------------------------
    def exportCurrentView(self, checked=False):
        """Write the rows currently in the table to a formatted .xlsx file.

        "Currently in the table" means what the tech can actually see: column
        filters and the sort order are applied, not the full unfiltered result.
        """
        rows = self._visible_rows()
        if not rows:
            hidden = self.model.rowCount()
            warning_box(
                self, "Nothing to export",
                "Every row is hidden by a column filter — clear it and try "
                "again." if hidden else
                "There is no data in the table. Run “View from DB” or a "
                "filter first.")
            return
        title = "DewK readings"
        path, _ = QFileDialog.getSaveFileName(
            self, "Export to Excel", f"dewk-{DewkDB.todaysdate()}.xlsx",
            "Excel workbook (*.xlsx)")
        if not path:
            return
        try:
            dewkExport.export_readings(rows, self.model.headers(), path, title=title)
        except Exception as e:
            critical_box(self, "Export failed", f"Could not write the file:\n{e}")
            return
        info_box(self, "Export complete", f"Saved:\n{path}")

    def exportEventsReport(self, checked=False):
        """Write the events list to a formatted .xlsx file.

        Columns: Sensor ID, Serial, Ch, Event, Start, End, Duration, Cause,
        Detail — the format the table used to show. The table always shows
        reading rows now, so the events format is delivered as an export. Run
        'Find events' (or apply a filter profile) first.
        """
        if not self._current_events:
            warning_box(
                self, "No events",
                "Run 'Find events' (or apply a filter profile) first — "
                "there are no events to export yet.")
            return
        # Filter events by the selected "Report by" field when the table is
        # filtered to specific values.
        events = self._current_events
        values = self._visible_report_values()
        if values is not None:
            attr = REPORT_ATTR.get(self._report_by, "serial")
            events = [e for e in events if str(e.get(attr, "")) in values]
        rows = events_to_rows(events)
        path, _ = QFileDialog.getSaveFileName(
            self, "Export events to Excel",
            f"dewk-events-{DewkDB.todaysdate()}.xlsx",
            "Excel workbook (*.xlsx)")
        if not path:
            return
        try:
            dewkExport.export_readings(rows, list(EVENT_COLUMNS), path,
                                       title="DewK events report")
        except Exception as e:
            critical_box(self, "Export failed", f"Could not write the file:\n{e}")
            return
        info_box(self, "Export complete", f"Saved:\n{path}")

    def _new_report_meta(self, **kwargs):
        """ReportMeta with shop id and limits citation read from config.ini."""
        shop_id, limits_ref = load_report_identity(self.CONFIG_FILE)
        return ReportMeta(shop_id=shop_id, limits_ref=limits_ref, **kwargs)

    def exportReadings(self, checked=False):
        """Build the OOT deviation-chart report and open the preview.

        An OOT chart needs a tolerance band, so its limits come from a filter
        profile (Filters menu): the active profile if one is applied, otherwise
        the tech is asked which profile to use. The report runs its own query
        from the current date range + sensor filters.
        """
        profile = self._active_profile
        if not isinstance(profile, FilterProfile):
            profile = self._choose_profile_for_report()
            if profile is None:
                return

        temp_limits = profile.temp_limits()
        hum_limits = profile.hum_limits()
        if temp_limits is None and hum_limits is None:
            warning_box(
                self, "No tolerance set",
                f"The filter profile '{profile.name}' has no temperature or "
                "humidity band enabled. Pick or create a profile with a "
                "tolerance band (Filters ▸ Manage profiles) to build an "
                "out-of-tolerance report.")
            return

        unit = profile.unit
        serial_label = REPORT_HEADER.get(self._report_by, "Serial")
        meta = self._new_report_meta(area="", unit=unit, serial_label=serial_label)
        if temp_limits is not None:
            meta.temp_center, meta.temp_tol = limits_from_minmax(*temp_limits)
        if hum_limits is not None:
            meta.hum_center, meta.hum_tol = limits_from_minmax(*hum_limits)
        # Held for _export_ready; the worker only returns the OOT rows.
        self._pending_export_meta = meta

        start, end = self._range_bounds()
        # The report runs its own query, so it can't inherit the table's column
        # filters directly — restrict it to the values the table is showing in
        # the selected "Report by" column so a filtered view and its report agree.
        report_col = REPORT_COLUMN.get(self._report_by, SERIAL_COLUMN)
        report_attr = REPORT_ATTR.get(self._report_by, "serial")
        values = self._visible_report_values()
        db_filename = self._db_filename
        rules = self.cause_rules

        def job(signals):
            db = DewkDB(db_filename)
            try:
                cursor = db.get_readings(start, end)
                rows = db.get_all_data_lines(cursor)
                if values is not None:
                    rows = [r for r in rows if str(r[report_col]) in values]
                oot = oot_readings(rows, temp_limits=temp_limits,
                                   hum_limits=hum_limits, temp_unit=unit,
                                   report_column=report_col)
                # The chart wants a real-world reason per row, but causes are
                # attributed to the contiguous run a row belongs to — so derive
                # the events too and copy each one's cause down onto its rows.
                signals.phase.emit("Attributing causes…")
                events = detect_events(rows, temp_limits=temp_limits,
                                       hum_limits=hum_limits, temp_unit=unit)
                stored = db.get_event_causes(event_key(e) for e in events)
            finally:
                db.close()
            dewkCauses.annotate(events, rules, stored)
            return dewkCauses.attach_causes_to_oot(oot, events,
                                                    report_attr=report_attr)

        self._start_job(job, self._export_ready, busy_text="Building report…")

    @pyqtSlot(object)
    def _export_ready(self, rows):
        meta = getattr(self, "_pending_export_meta", None) \
            or self._new_report_meta(area="", unit=self.temp_unit)
        self.statusLabel.setText(
            f"Ready — {len(rows)} out-of-tolerance reading(s)")
        ExportDialog(meta, rows, self).exec()

    def exportBlankReport(self, checked=False):
        """Open the report preview with no data so a blank template can print."""
        ExportDialog(self._new_report_meta(area="", unit=self.temp_unit), [], self).exec()

    def _choose_profile_for_report(self):
        """Ask which filter profile's tolerances to use for the OOT report.

        Returns a usable FilterProfile, or None if the tech cancels or has
        none with a tolerance band.
        """
        usable = [p for p in self.profiles
                  if p.temp_limits() is not None or p.hum_limits() is not None]
        if not usable:
            warning_box(
                self, "No filter profiles",
                "Create a filter profile with a temperature and/or humidity "
                "band first (Filters ▸ Manage profiles). The out-of-tolerance "
                "report uses a profile's limits as its tolerances.")
            return None
        if len(usable) == 1:
            return usable[0]
        names = [p.name for p in usable]
        name, ok = QInputDialog.getItem(
            self, "Choose profile",
            "Build the out-of-tolerance report using which filter profile?",
            names, 0, False)
        if not ok:
            return None
        for p in usable:
            if p.name == name:
                return p
        return None

    # ---- device / roster / maintenance dialogs -----------------------------
    def deviceSettings(self, checked=False):
        DeviceSettingsDialog(self, port=self._read_port()).exec()

    def knownSensors(self, checked=False):
        SensorListDialog(self.database, self).exec()

    def manageInstrumentAliases(self, checked=False):
        dialog = InstrumentAliasDialog(self.database.list_instrument_serials(),
                                       self.instrument_aliases, self)
        if not dialog.exec():
            return
        try:
            self.database.set_instrument_aliases(dialog.result_aliases)
        except (DewkDBError, sqlite3.Error) as e:
            critical_box(self, "Could not save aliases", str(e))
            return
        self.instrument_aliases = dialog.result_aliases
        if self.show_instrument_aliases:
            self._rerender_current_view()

    def toggleInstrumentAliases(self, on):
        self.show_instrument_aliases = bool(on)
        self._write_config_value("showInstrumentAliases", "true" if on else "false")
        self._rerender_current_view()

    def purgeNow(self, checked=False):
        """Prompt for an age and permanently delete readings older than it."""
        default_days = self._read_config_int("purgeDays", 0)
        days, ok = QInputDialog.getInt(
            self, "Purge old data",
            "Delete readings older than how many days?\n"
            "(This is permanent — back up first.)",
            value=default_days or 365, min=1, max=100000)
        if not ok:
            return
        answer = message_box(
            self, QMessageBox.Icon.Warning, "Confirm purge",
            f"Permanently delete all readings older than {days} day(s)?\n\n"
            "This cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            removed = self.database.purge_older_than(days)
        except DewkDBError as e:
            critical_box(self, "Purge failed", str(e))
            return
        info_box(self, "Purge complete", f"Deleted {removed} reading(s).")
        if self._current_view == "readings":
            self.viewDBBtn()

    # ---- filter profiles ---------------------------------------------------
    def manageProfiles(self, checked=False):
        dialog = FilterProfileDialog(self.profiles, self.temp_unit, self)
        if dialog.exec():
            self.profiles = dialog.result_profiles
            try:
                save_profiles(self.profiles)
            except OSError as e:
                critical_box(self, "Could not save profiles", str(e))
            self._rebuild_filter_bar()
            self._rebuild_filters_menu()

    def applyProfile(self, profile):
        self.findEventsBtn(profile)

    def _clear_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _rebuild_filter_bar(self):
        """Rebuild the bar above the table: profile buttons, then table tools.
        This is the filter bar above the table view aera: profile buttons, then table tools.
        The right-hand end always carries the column-filter controls, so the
        tech can see how much the table is hiding and undo it in one click.
        """
        self._clear_layout(self.filter_bar)
        if not self.profiles:
            hint = QLabel("No filter profiles — add them in Filters ▸ Manage profiles…")
            hint.setStyleSheet("color: gray;")
            self.filter_bar.addWidget(hint)
        else:
            for profile in self.profiles:
                btn = QPushButton(profile.name)
                btn.setToolTip(self._profile_tooltip(profile))
                btn.clicked.connect(
                    lambda _checked=False, p=profile: self.applyProfile(p))
                self.filter_bar.addWidget(btn)
        self.filter_bar.addStretch(1)

        self.row_count_label = QLabel("")
        self.row_count_label.setStyleSheet("color: gray;")
        self.filter_bar.addWidget(self.row_count_label)
        self.compact_btn = QPushButton("Compact")
        self.compact_btn.setCheckable(True)
        self.compact_btn.setChecked(self.compact_view)
        self.compact_btn.setToolTip(
            "Show one row per out-of-tolerance condition (start, first OOT "
            "reading, end, averages) instead of every reading. Needs a filter "
            "profile applied.")
        self.compact_btn.toggled.connect(self.toggleCompact)
        self.filter_bar.addWidget(self.compact_btn)
        self.clear_filters_btn = QPushButton("Clear column filters")
        self.clear_filters_btn.setToolTip(
            "Remove every column filter set from the table headers (▼).")
        self.clear_filters_btn.clicked.connect(self.proxy.clear_all)
        self.filter_bar.addWidget(self.clear_filters_btn)
        self._refresh_row_count()

    def _refresh_row_count(self):
        """Show 'N of M rows' whenever a column filter is hiding something."""
        label = getattr(self, "row_count_label", None)
        if label is None:
            return
        total = self.model.rowCount()
        shown = self.proxy.rowCount()
        filtered = bool(self.proxy.active_columns())
        label.setText((f"{shown} of {total} rows  " if filtered
                       else f"{total} rows  ") + self._compact_note)
        btn = getattr(self, "clear_filters_btn", None)
        if btn is not None:
            btn.setEnabled(filtered)

    def _rebuild_filters_menu(self):
        """Rebuild the Filters menu: Manage… plus one action per profile."""
        self.filters_menu.clear()
        act_manage = QAction("&Manage profiles…", self)
        act_manage.triggered.connect(self.manageProfiles)
        self.filters_menu.addAction(act_manage)
        if self.profiles:
            self.filters_menu.addSeparator()
            for profile in self.profiles:
                act = QAction(profile.name, self)
                act.setToolTip(self._profile_tooltip(profile))
                act.triggered.connect(
                    lambda _checked=False, p=profile: self.applyProfile(p))
                self.filters_menu.addAction(act)

    @staticmethod
    def _profile_tooltip(profile):
        parts = []
        t = profile.temp_limits()
        if t:
            parts.append(f"Temp {t[0]:g}–{t[1]:g}°{profile.unit}")
        h = profile.hum_limits()
        if h:
            parts.append(f"Humidity {h[0]:g}–{h[1]:g}%")
        return " · ".join(parts) or "No bands set"

    def about(self, checked=False):
        AboutDialog(self).exec()

    def help(self, checked=False):
        HelpDialog(self).exec()

    def progressbar_fill(self, fill):
        """Change status bar fill amount."""
        if fill <= 0:
            self.progress_bar.setHidden(True)
        else:
            self.progress_bar.setHidden(False)
            self.progress_bar.setValue(fill)

    # ---- background job runner ---------------------------------------------
    # One reusable QThread runner backs every long operation (retrieve, view,
    # find, export) so the window stays responsive instead of freezing. It uses
    # the canonical QObject-worker + moveToThread pattern: the job callable runs
    # on the worker thread and reports back through JobSignals, which Qt delivers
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
        keep_no_sensor = self._read_config_bool("storeNoSensorBlocks", True)

        self._start_job(
            lambda signals: self._retrieve_job(signals, datarange, keep_no_sensor),
            self._retrieve_succeeded,
            busy_text="Connecting to the DewK…",
            comm_error_port=self._read_port(),
            warn_serial=True,
        )

    def _retrieve_job(self, signals, datarange, keep_no_sensor=True):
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
                rows_stored = db.store_blocks(interpreter.to_db_blocks(),
                                              keep_no_sensor=keep_no_sensor)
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

    def _show_table(self, data, headers, sort_keys=None, objects=None):
        """Put new rows in the table, keeping the filter/sort machinery intact.

        A filter only survives if its column still means the same thing. Any
        column whose header changed is cleared, and a change of shape clears
        everything — so switching readings <-> events starts clean, while
        flipping °F/°C keeps a Serial filter and drops only the stale
        temperature one.
        """
        previous_headers = self.model.headers()
        self.model = TableModel(data, headers, sort_keys, objects)
        if len(headers) != len(previous_headers):
            self.proxy.clear_all()
        else:
            for column, (old, new) in enumerate(zip(previous_headers, headers)):
                if old != new:
                    self.proxy.clear_column(column)
        self.proxy.setSourceModel(self.model)
        self.proxy.invalidate()
        self._refresh_row_count()

    def _show_readings_view(self, rows, row_events=None):
        """Display reading rows in the 9-column table — the only table view.

        The 9th column ("Cause") shows the cause of the event each reading
        belongs to, or blank when no event detection has run or the reading
        is inside no event. `row_events` is the parallel list of per-row
        event objects that also backs the cause-annotation tools.
        """
        self._current_readings = rows
        self._current_row_events = row_events
        if self.compact_view:
            self._show_compact_view(rows, row_events)
            return
        self._compact_note = ""
        display = self._display_readings(rows)
        # Append the Cause column after unit conversion so TEMP_COLUMN is
        # still correct for _display_readings.
        if row_events is not None:
            display = [list(d) + [(e.get("cause") or "") if e else ""]
                       for d, e in zip(display, row_events)]
        else:
            display = [list(d) + [""] for d in display]
        self._show_table(display, self._reading_headers(), objects=row_events)

    def toggleCompact(self, on):
        self.compact_view = bool(on)
        self._rerender_current_view()

    def _compact_limits(self):
        """(temp_limits, hum_limits, unit) of the applied profile, or None.

        Only an events view produced by a filter profile has tolerance bands
        to compare against; plain readings / gap-only Find events do not.
        """
        profile = self._active_profile
        if self._current_view != "events" or profile is None:
            return None
        temp, hum = profile.temp_limits(), profile.hum_limits()
        if temp is None and hum is None:
            return None
        return temp, hum, profile.unit

    def _format_tq(self, temp, hum):
        """'T 78.40°F, H 62.1%' for whichever of the two values is given."""
        parts = []
        if temp is not None:
            if self.temp_unit == "F":
                temp = c_to_f(temp)
            parts.append(f"T {temp:.2f}{self._unit_symbol()}")
        if hum is not None:
            parts.append(f"H {hum:.1f}%")
        return ", ".join(parts)

    def _show_compact_view(self, rows, row_events):
        """One row per OOT condition, temperature and humidity merged.

        Each row's object is the list of events its readings belong to, so the
        right-click cause tools still work on a compact row.
        """
        limits = self._compact_limits()
        runs = oot_runs(rows, *limits) if limits else []
        self._compact_note = ("" if limits else
                              "Compact view needs a filter profile applied  ")
        aliases = self.instrument_aliases if self.show_instrument_aliases else {}
        display, objects = [], []
        for run in runs:
            instrument = aliases.get(str(run["instrument"]), run["instrument"])
            avg_t = run["avg_temp"]
            if avg_t is not None and self.temp_unit == "F":
                avg_t = c_to_f(avg_t)
            end_reading = (self._format_tq(run["end_temp"], run["end_hum"])
                           if run["ended"] else "still OOT")
            display.append([
                instrument, run["start"],
                self._format_tq(run["first_temp"], run["first_hum"]),
                run["end"], end_reading, run["serial"],
                None if avg_t is None else round(avg_t, 2),
                None if run["avg_hum"] is None else round(run["avg_hum"], 1),
            ])
            if row_events is not None:
                # Every event of this sensor overlapping the run — a merged
                # temperature + humidity run belongs to both events.
                start = _parse_ts(run["start"])
                last = _parse_ts(rows[run["rows"][-1]][0])
                objects.append([
                    e for e in self._current_events
                    if str(e["serial"]) == str(run["serial"])
                    and e["start"] <= last and start <= e["end"]
                    and e["type"] != EVENT_GAP])
        self._show_table(display, list(COMPACT_HEADERS),
                         objects=objects if row_events is not None else None)

    def _events_for_readings(self, rows, events):
        """Per-row: the event whose [start, end] window contains the reading.

        A reading belongs to an event when its serial matches and its timestamp
        falls within the event's start..end (inclusive). Readings with no serial
        (a disconnected channel) never belong to a tolerance/gap event.
        """
        by_serial = {}
        for e in events:
            by_serial.setdefault(str(e["serial"]), []).append(e)
        out = []
        for r in rows:
            match = None
            key = str(r[SERIAL_COLUMN] or "")
            if key:
                ts = _parse_ts(r[0])
                for e in by_serial.get(key, ()):
                    if e["start"] <= ts <= e["end"]:
                        match = e
                        break
            out.append(match)
        return out

    def _visible_rows(self):
        """Rows as the table currently shows them (column filters + sort applied)."""
        return self.proxy.visible_rows()

    def _visible_report_values(self):
        """Values of the 'Report by' field the table is showing, or None.

        Returns None (meaning "every sensor in the range") when no table has
        been loaded, no column filter is active, or the current table lacks
        the selected column — so the report behaves as before until the tech
        actually filters something.
        """
        if self._current_view is None or not self.proxy.active_columns():
            return None
        header = REPORT_HEADER.get(self._report_by, "Serial")
        if self.compact_view and header == "Serial":
            header = "Sensor Serial"
        if header not in self.model.headers():
            return None
        values = {str(v) for v in self.proxy.visible_column_values(header)}
        if (REPORT_COLUMN.get(self._report_by) == INSTRUMENT_COLUMN
                and self.show_instrument_aliases):
            # The column shows aliases, but the report filters raw serials.
            serials = set()
            for v in values:
                matches = [s for s, a in self.instrument_aliases.items() if a == v]
                serials.update(matches or [v])
            values = serials
        return values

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
        """Re-display the current rows so they reflect the unit.

        The table only ever shows reading rows now, so either view re-renders
        the cached readings in place (no DB round-trip) — a unit toggle is
        instant. If nothing is cached yet, fall back to a fresh DB read.
        """
        if self._current_readings:
            self._show_readings_view(self._current_readings,
                                     self._current_row_events)
        elif self._current_view == "readings":
            self.viewDBBtn()

    def _display_readings(self, rows):
        """Copy reading rows for display: temperature in the active unit and,
        when View ▸ Show instrument aliases is on, the alias in place of the
        instrument ID (instruments without one keep their ID)."""
        to_f = self.temp_unit == "F"
        aliases = self.instrument_aliases if self.show_instrument_aliases else {}
        if not to_f and not aliases:
            return rows
        out = []
        for row in rows:
            row = list(row)
            if to_f and row[TEMP_COLUMN] is not None:
                row[TEMP_COLUMN] = c_to_f(row[TEMP_COLUMN])
            if aliases:
                row[INSTRUMENT_COLUMN] = aliases.get(
                    str(row[INSTRUMENT_COLUMN]), row[INSTRUMENT_COLUMN])
            out.append(row)
        return out

    # ---- table buttons -----------------------------------------------------
    def viewDBBtn(self, c=None):
        # Capture the query inputs on the GUI thread; the DB read runs in a
        # worker (which opens its own DewkDB — connections are thread-bound).
        self._current_view = "readings"
        start, end = self._range_bounds()
        db_filename = self._db_filename

        def job(signals):
            db = DewkDB(db_filename)
            try:
                cursor = db.get_readings(start, end)
                return db.get_all_data_lines(cursor)
            finally:
                db.close()

        self._start_job(job, self._readings_loaded,
                        busy_text="Collecting data from database…")

    @pyqtSlot(object)
    def _readings_loaded(self, data):
        self._show_readings_view(data)
        self.statusLabel.setText(f"Ready — {len(data)} reading(s)")

    def findEventsBtn(self, profile=None):
        """Show OOT/gap events for the current range.

        With a FilterProfile, the profile's tolerance bands (in its own unit)
        flag out-of-tolerance periods. Without one (the left-panel "Find
        events" button), only reading gaps are reported. Called both from a
        QAction/clicked signal (which passes a bool) and from applyProfile, so
        a non-profile argument is treated as "no profile".
        """
        if not isinstance(profile, FilterProfile):
            profile = None
        self._active_profile = profile
        self._current_view = "events"
        start, end = self._range_bounds()

        if profile is not None:
            temp_limits = profile.temp_limits()
            hum_limits = profile.hum_limits()
            unit = profile.unit
        else:
            temp_limits = hum_limits = None
            unit = self.temp_unit

        # Remembered for the status line in _events_loaded (a slot only gets the
        # events back, not the profile that produced them).
        self._pending_event_suffix = f" [{profile.name}]" if profile else ""
        db_filename = self._db_filename

        # Detection only — causes are attributed separately by
        # Causes ▸ Apply causes (applyCauses).
        def job(signals):
            db = DewkDB(db_filename)
            try:
                cursor = db.get_readings(start, end)
                rows = db.get_all_data_lines(cursor)
            finally:
                db.close()
            # Limits are given in the profile's unit; detect_events converts
            # them to stored °C for comparison and reports in that unit.
            events = detect_events(rows, temp_limits=temp_limits,
                                   hum_limits=hum_limits, temp_unit=unit)
            return rows, events

        self._start_job(job, self._events_loaded,
                        busy_text="Analyzing readings…")

    @pyqtSlot(object)
    def _events_loaded(self, payload):
        rows, events = payload
        self._current_events = events
        # The table always shows reading rows; events are kept as per-row
        # objects so the cause-annotation tools (right-click, Ask AI) still
        # work on the readings a tech has selected.
        row_events = self._events_for_readings(rows, events)
        self._show_readings_view(rows, row_events)
        suffix = getattr(self, "_pending_event_suffix", "")
        self.statusLabel.setText(
            f"Ready — {len(rows)} reading(s), {len(events)} event(s)"
            f"{suffix}")

    def applyCauses(self, checked=False):
        """Attribute a cause to every event the last filter / Find events found.

        Precedence is manual → correlation → AI → rule (see dewkCauses.annotate).
        Kept apart from findEventsBtn so applying a filter only finds the
        out-of-tolerance periods; the tech chooses when to explain them.
        """
        if not self._current_events:
            warning_box(self, "No events",
                        "Apply a filter profile (or run “Find events”) "
                        "first — there are no events to explain yet.")
            return
        events = self._current_events
        db_filename = self._db_filename
        rules = self.cause_rules

        def job(signals):
            db = DewkDB(db_filename)
            try:
                stored = db.get_event_causes(event_key(e) for e in events)
            finally:
                db.close()
            # In place: the per-row event objects in the table are these dicts.
            return dewkCauses.annotate(events, rules, stored)

        self._start_job(job, self._causes_applied,
                        busy_text="Attributing causes…")

    @pyqtSlot(object)
    def _causes_applied(self, events):
        self._show_readings_view(self._current_readings,
                                 self._current_row_events)
        unexplained = len(dewkCauses.unexplained(events))
        note = f", {unexplained} without a cause" if unexplained else ""
        self.statusLabel.setText(
            f"Ready — causes applied to {len(events)} event(s){note}")

    # ---- causes ------------------------------------------------------------
    def _table_context_menu(self, point):
        """Right-click menu: set/clear a cause for the event behind a reading.

        Available whenever event detection has run and the current readings are
        tagged with their events (Find events / a filter profile). 'Set cause'
        acts on the event each selected reading belongs to; readings inside no
        event are ignored.
        """
        if not self._current_events or self._current_row_events is None:
            return
        events = self._selected_events()
        if not events:
            return
        menu = QMenu(self)
        act_set = menu.addAction(f"Set cause for {len(events)} event(s)…")
        act_clear = menu.addAction("Clear cause")
        chosen = menu.exec(self.data_view.viewport().mapToGlobal(point))
        if chosen is act_set:
            self._set_cause_for(events)
        elif chosen is act_clear:
            self._store_causes({event_key(e): "" for e in events})

    def _selected_events(self):
        """The event dicts behind the selected rows.

        Goes through the model's row objects rather than row numbers: sorting
        reorders the rows, so an index into the original event list would point
        at the wrong event as soon as the tech sorts a column.
        """
        events = []
        for index in self.data_view.selectionModel().selectedRows():
            obj = self.model.object_at(self.proxy.mapToSource(index).row())
            # A compact row stands for several readings, hence several events.
            for event in (obj if isinstance(obj, list) else [obj]):
                if event is not None and all(event is not e for e in events):
                    events.append(event)
        return events

    def _set_cause_for(self, events):
        existing = next((e["cause"] for e in events if e.get("cause")), "")
        sample = events[0]
        text, ok = QInputDialog.getText(
            self, "Set cause",
            f"Real-world reason for {len(events)} event(s)\n"
            f"(e.g. “{sample['type']}” on {sample['start']:%d %b %H:%M}):",
            QLineEdit.EchoMode.Normal, existing)
        if not ok:
            return
        self._store_causes({event_key(e): text for e in events})

    def _store_causes(self, causes, source="manual"):
        """Persist {event_key: cause} and refresh the table in place."""
        db = DewkDB(self._db_filename)
        try:
            db.set_event_causes(causes, source=source)
        except DewkDBError as e:
            critical_box(self, "Could not save cause", str(e))
            return
        finally:
            db.close()
        for event in self._current_events:
            key = event_key(event)
            if key in causes:
                cause = causes[key]
                event["cause"] = cause or None
                event["cause_source"] = source if cause else None
        # The table shows readings; refresh it in place so the per-row event
        # objects (mutated above) stay current for the cause tools.
        self._show_readings_view(self._current_readings,
                                 self._current_row_events)
        saved = sum(1 for c in causes.values() if c)
        remaining = len(dewkCauses.unexplained(self._current_events))
        self.statusLabel.setText(
            f"Ready — {saved} cause(s) saved, {remaining} event(s) "
            f"still without one")

    def manageCauseRules(self, checked=False):
        dialog = CauseRulesDialog(self.cause_rules, self)
        if dialog.exec():
            self.cause_rules = dialog.result_rules
            try:
                dewkCauses.save_rules(self.cause_rules)
            except OSError as e:
                critical_box(self, "Could not save cause rules", str(e))
                return
            if self._current_view == "events" and self._current_events:
                self.applyCauses()

    _WMO_CODES = {
        0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
        45: "Fog", 48: "Depositing rime fog",
        51: "Light drizzle", 53: "Moderate drizzle", 55: "Dense drizzle",
        56: "Light freezing drizzle", 57: "Dense freezing drizzle",
        61: "Slight rain", 63: "Moderate rain", 65: "Heavy rain",
        66: "Light freezing rain", 67: "Heavy freezing rain",
        71: "Slight snow", 73: "Moderate snow", 75: "Heavy snow", 77: "Snow grains",
        80: "Slight rain showers", 81: "Moderate rain showers", 82: "Violent rain showers",
        85: "Slight snow showers", 86: "Heavy snow showers",
        95: "Thunderstorm", 96: "Thunderstorm with slight hail", 99: "Thunderstorm with heavy hail",
    }
    _EXTREME_CODES = {95, 96, 99}

    def _fetch_weather(self, location, start_date, end_date):
        """Fetch daily weather summaries from Open-Meteo (free, no API key).

        Returns {date_str: weather_description} or {} on any failure.
        Runs synchronously with a 10s timeout per call; failures are silent
        (the AI payload works without weather, just less context).
        """
        if not location or not start_date or not end_date:
            return {}
        try:
            # Geocode the location name to lat/lon
            geo_url = ("https://geocoding-api.open-meteo.com/v1/search?name="
                       + urllib.parse.quote(location) + "&count=1&language=en&format=json")
            req = urllib.request.Request(geo_url, headers={"User-Agent": "DewK-Logger/1.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                geo = json.loads(resp.read().decode())
            results = geo.get("results") or []
            if not results:
                return {}
            lat, lon = results[0]["latitude"], results[0]["longitude"]
            resolved_name = results[0].get("name", location)
            admin1 = results[0].get("admin1", "")
            country = results[0].get("country", "")
            place = ", ".join(p for p in (resolved_name, admin1, country) if p)

            # Fetch daily weather for the date range from the archive API
            weather_url = (
                f"https://archive-api.open-meteo.com/v1/archive?latitude={lat}"
                f"&longitude={lon}&start_date={start_date}&end_date={end_date}"
                f"&daily=temperature_2m_max,temperature_2m_min,precipitation_sum,"
                f"weather_code,wind_speed_10m_max&timezone=auto")
            req2 = urllib.request.Request(weather_url, headers={"User-Agent": "DewK-Logger/1.0"})
            with urllib.request.urlopen(req2, timeout=10) as resp:
                wx = json.loads(resp.read().decode())
            daily = wx.get("daily") or {}
            times = daily.get("time") or []
            t_max = daily.get("temperature_2m_max") or []
            t_min = daily.get("temperature_2m_min") or []
            precip = daily.get("precipitation_sum") or []
            codes = daily.get("weather_code") or []
            wind = daily.get("wind_speed_10m_max") or []

            out = {}
            for i, date in enumerate(times):
                parts = []
                if i < len(t_max) and t_max[i] is not None:
                    parts.append(f"High {t_max[i]:.0f}C")
                if i < len(t_min) and t_min[i] is not None:
                    parts.append(f"Low {t_min[i]:.0f}C")
                if i < len(precip) and precip[i] and precip[i] > 0:
                    parts.append(f"{precip[i]:.1f}mm precip")
                if i < len(codes) and codes[i] is not None:
                    wmo = int(codes[i])
                    desc = self._WMO_CODES.get(wmo, f"Code {wmo}")
                    parts.append(desc)
                    if wmo in self._EXTREME_CODES:
                        parts.append("(EXTREME)")
                if i < len(wind) and wind[i] and wind[i] > 30:
                    parts.append(f"wind {wind[i]:.0f}km/h")
                out[date] = ", ".join(parts) if parts else "No data"
            out["_place"] = place  # resolved location name for display
            return out
        except Exception:
            return {}

    def askAI(self, checked=False):
        """Hand the unexplained events to an external AI and take the reply back.

        Before building the payload, detected temporal patterns and (when a
        location is set) local weather data are gathered so the AI can
        correlate events with environmental conditions.
        """
        if not self._current_events:
            warning_box(self, "No events",
                        "Run \u201cFind events\u201d (or apply a filter profile) first \u2014 "
                        "there is nothing to explain yet.")
            return
        todo = dewkCauses.unexplained(self._current_events)
        if not todo:
            info_box(self, "Nothing to ask",
                     "Every event already has a cause. Clear one first if you "
                     "want the AI to take another look.")
            return

        # Detect temporal patterns (weekly, monthly, semiannual, yearly),
        # grouped by instrument serial (most stable identity).
        patterns = dewkCauses.detect_patterns(self._current_events)

        # Fetch weather for the event date range when a location is set.
        location = self.location_edit.text().strip()
        weather = {}
        if location:
            start, end = self._range_bounds()
            # Open-Meteo archive API wants YYYY-MM-DD
            start_date = start.split(" ")[0] if " " in start else start
            end_date = end.split(" ")[0] if " " in end else end
            weather = self._fetch_weather(location, start_date, end_date)

        context = self._ai_context()
        if weather and weather.get("_place"):
            context["location"] = weather.pop("_place")
        if patterns:
            context["detected_patterns"] = len(patterns)

        payload, index = dewkCauses.to_ai_payload(
            self._current_events, context=context,
            patterns=patterns, weather=weather)

        # Read saved Ollama settings from config.ini
        ollama_host = self._read_ollama_config("ollama_host",
                                                DEFAULT_HOST)
        ollama_model = self._read_ollama_config("ollama_model",
                                                 DEFAULT_MODEL)

        dialog = AskAIDialog(payload, len(todo), patterns, weather,
                             ollama_host=ollama_host,
                             ollama_model=ollama_model, parent=self)
        if not dialog.exec() or not dialog.result_response:
            return

        # Save the model the user picked back to config.ini
        self._write_ollama_config("ollama_model", dialog.ollama_model)
        self._write_ollama_config("ollama_host", dialog.ollama_host)

        causes = dewkCauses.apply_ai_response(dialog.result_response, index)
        if not causes:
            warning_box(
                self, "Nothing applied",
                "None of the ids in that reply matched the groups that were "
                "sent. Ask the AI to reply with the same group ids (g1, g2, \u2026).")
            return
        self._store_causes(causes, source="ai")

        # Show AI-detected patterns in the status bar
        if dialog.result_patterns:
            count = len(dialog.result_patterns)
            self.statusLabel.setText(
                self.statusLabel.text() +
                f"  |  AI detected {count} additional pattern(s)")

    def _ai_context(self):
        """The shared background sent once, instead of repeated per event."""
        context = {
            "instrument": "Fluke/Hart Scientific DewK 1620 thermohygrometer",
            "setting": "calibration shop / laboratory area environmental log",
            "temperature_unit": self.temp_unit,
            "rules_already_applied": [r.name for r in self.cause_rules],
        }
        profile = self._active_profile
        if isinstance(profile, FilterProfile):
            context["tolerance_profile"] = profile.name
            if profile.temp_limits():
                low, high = profile.temp_limits()
                context["temperature_band"] = f"{low:g}–{high:g} °{profile.unit}"
            if profile.hum_limits():
                low, high = profile.hum_limits()
                context["humidity_band"] = f"{low:g}–{high:g} %"
        location = self.location_edit.text().strip() if hasattr(self, "location_edit") else ""
        if location:
            context["location"] = location
        return context

    def _read_ollama_config(self, key, fallback=""):
        """Read an Ollama setting from the [default] section of config.ini."""
        config = configparser.ConfigParser()
        config.optionxform = str
        try:
            config.read(self.CONFIG_FILE)
            return config.get("default", key, fallback=fallback).strip()
        except configparser.Error:
            return fallback

    def _write_ollama_config(self, key, value):
        """Persist an Ollama setting to the [default] section of config.ini."""
        self._write_config_value(key, value)

    def clearStoredCauses(self, checked=False):
        confirm = message_box(
            self, QMessageBox.Icon.Warning, "Clear stored causes",
            "Delete every cause saved against an event (typed by hand or "
            "applied from an AI reply)?\n\nRule-derived causes are not stored "
            "and will simply be recalculated.",
            buttons=QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            default=QMessageBox.StandardButton.Cancel)
        if confirm != QMessageBox.StandardButton.Yes:
            return
        db = DewkDB(self._db_filename)
        try:
            removed = db.clear_event_causes()
        finally:
            db.close()
        self.statusLabel.setText(f"Ready — cleared {removed} stored cause(s)")
        if self._current_view == "events" and self._current_events:
            self.applyCauses()


if __name__ == '__main__':
    app = QApplication(sys.argv)
    icon_file = resource_path("DEWKimg.ico")
    if Path(icon_file).exists():
        app.setWindowIcon(QIcon(icon_file))
    try:
        window = MainWindow()
    except DewkDBError as err:
        # The database can't be opened (e.g. an old, incompatible file). Show a
        # clear, copyable message instead of dying with a traceback on startup.
        critical_box(None, "Database error", str(err))
        sys.exit(1)
    window.show()
    sys.exit(app.exec())

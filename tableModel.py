from PyQt6.QtCore import QAbstractTableModel, Qt
from datetime import datetime


class TableModel(QAbstractTableModel):
    """Generic read-only table model for lists of row-lists.

    Optionally takes column headers; values are formatted for display
    (datetimes, floats, None) without mutating the underlying data.
    """

    def __init__(self, data=None, headers=None):
        super().__init__()
        self._data = data or []
        self._headers = headers or []

    def rows(self):
        """The underlying row data (used by the Excel export)."""
        return self._data

    def headers(self):
        """The column headers (used by the Excel export)."""
        return self._headers

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        value = self._data[index.row()][index.column()]
        if isinstance(value, datetime):
            return value.strftime("%Y-%m-%d %H:%M:%S")
        if isinstance(value, float):
            return f"{value:.2f}"
        if value is None:
            return ""
        return str(value)

    def rowCount(self, index=None):
        return len(self._data)

    def columnCount(self, index=None):
        if self._headers:
            return len(self._headers)
        return len(self._data[0]) if self._data else 0

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal:
            if section < len(self._headers):
                return self._headers[section]
            return str(section + 1)
        return str(section + 1)

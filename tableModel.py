from PyQt6.QtCore import QAbstractTableModel, Qt
from datetime import datetime

# Role serving the raw, comparable value behind a cell. Sorting uses this
# instead of the display string, so 9.5 sorts below 10.0 and "1h 02m" sorts by
# its real length rather than alphabetically.
SORT_ROLE = Qt.ItemDataRole.UserRole + 1


def sort_key(value):
    """Total ordering across the mixed types a table cell can hold.

    Rank first so blanks sort before numbers before text, then compare within a
    rank. Without this a column holding both numbers and None raises TypeError
    the moment the tech clicks the header.
    """
    if value is None or value == "":
        return (0, 0.0, "")
    if isinstance(value, datetime):
        return (1, value.timestamp(), "")
    if isinstance(value, bool):
        return (1, float(value), "")
    if isinstance(value, (int, float)):
        return (1, float(value), "")
    try:
        return (1, float(value), "")
    except (TypeError, ValueError):
        pass
    return (2, 0.0, str(value).casefold())


class TableModel(QAbstractTableModel):
    """Generic read-only table model for lists of row-lists.

    Optionally takes column headers; values are formatted for display
    (datetimes, floats, None) without mutating the underlying data.

    `sort_keys` is an optional parallel list-of-row-lists supplying the value to
    sort each cell by, for columns whose display text isn't sortable (see
    dewkAnalysis.events_sort_keys). Where it is omitted the raw cell value is
    used, which is already correct for numbers and ISO timestamps.

    `objects` is an optional parallel list of whatever each row was built from
    (an event dict, say). It is permuted along with the rows on sort, so a
    caller can go from a selected row back to its source object without
    tracking indexes itself.
    """

    def __init__(self, data=None, headers=None, sort_keys=None, objects=None):
        super().__init__()
        self._data = data or []
        self._headers = headers or []
        self._sort_keys = sort_keys
        self._objects = objects

    def rows(self):
        """The underlying row data (used by the Excel export)."""
        return self._data

    def object_at(self, row):
        """The object row `row` was built from, or None if none was supplied."""
        if self._objects is None or not 0 <= row < len(self._objects):
            return None
        return self._objects[row]

    def headers(self):
        """The column headers (used by the Excel export)."""
        return self._headers

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role == SORT_ROLE:
            return self._sort_value(index.row(), index.column())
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

    def _sort_value(self, row, column):
        if self._sort_keys is not None and row < len(self._sort_keys):
            keys = self._sort_keys[row]
            if column < len(keys):
                return keys[column]
        return self._data[row][column]

    def sort(self, column, order=Qt.SortOrder.AscendingOrder):
        """Reorder the rows in place by `column`.

        Sorting happens here rather than in the proxy's lessThan() for speed:
        lessThan is a Python callback invoked O(n log n) times, which on a
        quarter-million readings meant ~9M round trips into the model and a
        ten-second freeze. Computing each row's key once and handing the
        comparison to list.sort() turns that into a fraction of a second.
        """
        if not self._data or not 0 <= column < self.columnCount():
            return
        keys = [sort_key(self._sort_value(row, column))
                for row in range(len(self._data))]
        indexes = sorted(range(len(self._data)), key=keys.__getitem__,
                         reverse=order == Qt.SortOrder.DescendingOrder)
        if indexes == list(range(len(self._data))):
            return  # already in this order; don't churn the view

        self.layoutAboutToBeChanged.emit()
        self._data = [self._data[i] for i in indexes]
        if self._sort_keys is not None:
            self._sort_keys = [self._sort_keys[i] for i in indexes]
        if self._objects is not None:
            self._objects = [self._objects[i] for i in indexes]
        self.layoutChanged.emit()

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

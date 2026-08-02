"""Excel-style per-column filtering and sorting for the main table view.

Three pieces that snap onto any QTableView backed by tableModel.TableModel:

    ColumnFilterProxy  keeps the per-column filter state and does the filtering
                       and sorting. Sorting uses the model's SORT_ROLE (the raw
                       value) rather than the display string, so temperatures
                       sort numerically and durations chronologically.
    FilterHeaderView   draws a filter glyph at the right of each header section
                       and opens the popup when it is clicked. A click anywhere
                       else on the section still sorts, as Qt normally does.
    ColumnFilterMenu   the popup itself: sort buttons, a search box and a
                       checkbox list of the values present in that column.

This replaces the old free-text "Sensor ID" / "Serial number" boxes that were
compiled into the SQL query: filtering now happens on the loaded rows, so a tech
can narrow, widen and re-sort without going back to the database.
"""
from PyQt6.QtCore import QSortFilterProxyModel, QRect, Qt, pyqtSignal
from PyQt6.QtGui import QPainter
from PyQt6.QtWidgets import (
    QCheckBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QStyle, QStyleOptionHeader, QVBoxLayout,
    QWidget,
)

from tableModel import SORT_ROLE, sort_key

# Above this many distinct values a checkbox list stops being usable (and slow
# to build), so the popup switches to search-only "contains" mode.
MAX_DISTINCT = 1000

# Width reserved at the right of each header section for the filter glyph.
GLYPH_WIDTH = 16

# Re-exported so callers (and tests) have one place to reason about ordering.
_sort_key = sort_key


class ColumnFilterProxy(QSortFilterProxyModel):
    """Filters rows by per-column value sets, Excel autofilter style.

    Each entry in `_allowed` is the set of display strings kept for that column;
    a column with no entry is unfiltered. `_contains` holds an optional
    case-insensitive substring per column, used for columns with too many
    distinct values to list.
    """

    filtersChanged = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._allowed = {}
        self._contains = {}
        self.setSortRole(SORT_ROLE)
        self.setDynamicSortFilter(False)

    # ---- filter state ------------------------------------------------------
    def active_columns(self):
        """Columns that are currently narrowing the view."""
        return set(self._allowed) | set(self._contains)

    def is_filtered(self, column):
        return column in self._allowed or column in self._contains

    def set_column_filter(self, column, allowed=None, contains=None):
        """Filter `column` to `allowed` display values and/or a substring.

        Passing None for both clears the column.
        """
        self._allowed.pop(column, None)
        self._contains.pop(column, None)
        if allowed is not None:
            self._allowed[column] = set(allowed)
        if contains:
            self._contains[column] = contains.casefold()
        self.invalidateFilter()
        self.filtersChanged.emit()

    def clear_column(self, column):
        self.set_column_filter(column, None, None)

    def clear_all(self):
        if not self._allowed and not self._contains:
            return
        self._allowed.clear()
        self._contains.clear()
        self.invalidateFilter()
        self.filtersChanged.emit()

    # ---- filtering ---------------------------------------------------------
    def _display(self, source_row, column):
        model = self.sourceModel()
        return str(model.data(model.index(source_row, column),
                              Qt.ItemDataRole.DisplayRole) or "")

    def _row_passes(self, source_row, skip_column=None):
        for column, allowed in self._allowed.items():
            if column == skip_column:
                continue
            if self._display(source_row, column) not in allowed:
                return False
        for column, needle in self._contains.items():
            if column == skip_column:
                continue
            if needle not in self._display(source_row, column).casefold():
                return False
        return True

    def filterAcceptsRow(self, source_row, source_parent):
        return self._row_passes(source_row)

    def sort(self, column, order=Qt.SortOrder.AscendingOrder):
        """Sort by reordering the source rows, not through lessThan().

        QSortFilterProxyModel would call lessThan() O(n log n) times, and every
        one of those calls crosses back into Python to read the model — far too
        slow once a view holds a few hundred thousand readings. TableModel.sort
        computes each key once instead. The proxy keeps its own sort column
        unset so it presents the source order as-is.
        """
        model = self.sourceModel()
        if model is None:
            return
        sorter = getattr(model, "sort", None)
        if sorter is None:
            super().sort(column, order)
            return
        sorter(column, order)

    # ---- popup support -----------------------------------------------------
    def distinct_values(self, column):
        """Values available in `column` given every *other* column's filter.

        Excel semantics: opening a column's dropdown shows what you could still
        pick there, without that column's own selection narrowing the list (so
        re-checking a value you just unchecked is possible).

        Returns (sorted_values, truncated) — `truncated` is True when the column
        holds more than MAX_DISTINCT distinct values and the list is unusable.
        """
        model = self.sourceModel()
        if model is None:
            return [], False
        values = set()
        for source_row in range(model.rowCount()):
            if not self._row_passes(source_row, skip_column=column):
                continue
            values.add(self._display(source_row, column))
            if len(values) > MAX_DISTINCT:
                return [], True
        return sorted(values, key=_sort_key), False

    def selected_values(self, column):
        """The checked set for `column`, or None when it is unfiltered."""
        allowed = self._allowed.get(column)
        return None if allowed is None else set(allowed)

    def contains_text(self, column):
        return self._contains.get(column, "")

    def visible_rows(self):
        """Source rows in the order they are displayed (filtered and sorted).

        This is what an export of "the current view" must use — anything else
        would silently ignore the filter the tech just applied.
        """
        model = self.sourceModel()
        if model is None:
            return []
        source_rows = getattr(model, "rows", lambda: [])()
        out = []
        for row in range(self.rowCount()):
            source_row = self.mapToSource(self.index(row, 0)).row()
            if 0 <= source_row < len(source_rows):
                out.append(source_rows[source_row])
        return out

    def visible_column_values(self, header_name):
        """Distinct values shown in the column titled `header_name`.

        Used to make the out-of-tolerance report honour the table's filter
        without the report having to know anything about proxies.
        """
        model = self.sourceModel()
        if model is None:
            return set()
        headers = getattr(model, "headers", lambda: [])()
        if header_name not in headers:
            return set()
        column = headers.index(header_name)
        return {self.index(row, column).data(Qt.ItemDataRole.DisplayRole)
                for row in range(self.rowCount())}


class ColumnFilterMenu(QWidget):
    """Popup for one column: sort, search, and tick the values to keep."""

    def __init__(self, proxy, column, title, parent=None):
        super().__init__(parent, Qt.WindowType.Popup)
        self._proxy = proxy
        self._column = column
        self._values, self._truncated = proxy.distinct_values(column)
        self._build_ui(title)

    def _build_ui(self, title):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        heading = QLabel(f"<b>{title}</b>")
        layout.addWidget(heading)

        sort_row = QHBoxLayout()
        asc = QPushButton("Sort ↑")
        asc.clicked.connect(lambda: self._sort(Qt.SortOrder.AscendingOrder))
        desc = QPushButton("Sort ↓")
        desc.clicked.connect(lambda: self._sort(Qt.SortOrder.DescendingOrder))
        sort_row.addWidget(asc)
        sort_row.addWidget(desc)
        layout.addLayout(sort_row)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search…")
        self.search.setText(self._proxy.contains_text(self._column))
        layout.addWidget(self.search)

        if self._truncated:
            # Too many distinct values to tick one by one (a timestamp column,
            # typically): the search box becomes a plain "contains" filter.
            note = QLabel("Too many distinct values to list —\nfilter by search text instead.")
            note.setStyleSheet("color: gray;")
            layout.addWidget(note)
            self.select_all = None
            self.value_list = None
        else:
            self.select_all = QCheckBox("(Select all)")
            self.select_all.setTristate(True)
            self.select_all.clicked.connect(self._toggle_all)
            layout.addWidget(self.select_all)

            self.value_list = QListWidget()
            self.value_list.setMinimumSize(200, 220)
            selected = self._proxy.selected_values(self._column)
            for value in self._values:
                item = QListWidgetItem(value if value != "" else "(blank)")
                item.setData(Qt.ItemDataRole.UserRole, value)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                checked = selected is None or value in selected
                item.setCheckState(Qt.CheckState.Checked if checked
                                   else Qt.CheckState.Unchecked)
                self.value_list.addItem(item)
            self.value_list.itemChanged.connect(self._refresh_select_all)
            layout.addWidget(self.value_list)
            self.search.textChanged.connect(self._filter_list)
            self._refresh_select_all()

        button_row = QHBoxLayout()
        clear = QPushButton("Clear")
        clear.setToolTip("Remove this column's filter.")
        clear.clicked.connect(self._clear)
        ok = QPushButton("Apply")
        ok.setDefault(True)
        ok.clicked.connect(self._apply)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.close)
        button_row.addWidget(clear)
        button_row.addStretch(1)
        button_row.addWidget(ok)
        button_row.addWidget(cancel)
        layout.addLayout(button_row)

    # ---- behaviour ---------------------------------------------------------
    def _sort(self, order):
        self._proxy.sort(self._column, order)
        self.close()

    def _filter_list(self, text):
        """Hide list entries that don't match the search box (ticks are kept)."""
        needle = text.casefold()
        for i in range(self.value_list.count()):
            item = self.value_list.item(i)
            item.setHidden(needle not in item.text().casefold())

    def _toggle_all(self):
        # A tristate box reports PartiallyChecked when clicked out of the mixed
        # state; treat anything that isn't fully unchecked as "check them all".
        check = (Qt.CheckState.Unchecked if self.select_all.checkState() == Qt.CheckState.Unchecked
                 else Qt.CheckState.Checked)
        self.select_all.setCheckState(check)
        self.value_list.blockSignals(True)
        for i in range(self.value_list.count()):
            item = self.value_list.item(i)
            if not item.isHidden():
                item.setCheckState(check)
        self.value_list.blockSignals(False)

    def _refresh_select_all(self, *_args):
        total = self.value_list.count()
        checked = sum(1 for i in range(total)
                      if self.value_list.item(i).checkState() == Qt.CheckState.Checked)
        self.select_all.blockSignals(True)
        if checked == 0:
            self.select_all.setCheckState(Qt.CheckState.Unchecked)
        elif checked == total:
            self.select_all.setCheckState(Qt.CheckState.Checked)
        else:
            self.select_all.setCheckState(Qt.CheckState.PartiallyChecked)
        self.select_all.blockSignals(False)

    def _clear(self):
        self._proxy.clear_column(self._column)
        self.close()

    def _apply(self):
        contains = self.search.text().strip()
        if self.value_list is None:
            self._proxy.set_column_filter(self._column, None, contains or None)
            self.close()
            return
        checked = [self.value_list.item(i).data(Qt.ItemDataRole.UserRole)
                   for i in range(self.value_list.count())
                   if self.value_list.item(i).checkState() == Qt.CheckState.Checked]
        # Everything ticked means "no filter" — keeping a full allow-set would
        # wrongly hide rows that arrive later on a refresh.
        allowed = None if len(checked) == len(self._values) else checked
        self._proxy.set_column_filter(self._column, allowed, None)
        self.close()


class FilterHeaderView(QHeaderView):
    """Header that shows a filter glyph per column and opens the popup."""

    def __init__(self, proxy, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._proxy = proxy
        self.setSectionsClickable(True)
        self.setSortIndicatorShown(True)
        self.setHighlightSections(True)
        proxy.filtersChanged.connect(self.viewport().update)

    def paintSection(self, painter, rect, logicalIndex):
        # Draw the stock header (label, sort indicator) into a slightly narrower
        # rect, then put the glyph in the space that leaves.
        painter.save()
        label_rect = QRect(rect.left(), rect.top(),
                           max(rect.width() - GLYPH_WIDTH, 0), rect.height())
        super().paintSection(painter, label_rect, logicalIndex)
        painter.restore()

        # Repaint the header background under the glyph so the label text can't
        # bleed into it, then draw the glyph itself.
        painter.save()
        glyph_rect = QRect(rect.right() - GLYPH_WIDTH, rect.top(),
                           GLYPH_WIDTH, rect.height())
        option = QStyleOptionHeader()
        self.initStyleOption(option)
        option.rect = glyph_rect
        option.section = logicalIndex
        option.text = ""
        option.sortIndicator = QStyleOptionHeader.SortIndicator.None_
        self.style().drawControl(QStyle.ControlElement.CE_HeaderSection,
                                 option, painter, self)
        active = self._proxy.is_filtered(logicalIndex)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        if active:
            font = painter.font()
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(self.palette().highlight().color())
        painter.drawText(glyph_rect, Qt.AlignmentFlag.AlignCenter, "▼")
        painter.restore()

    def mousePressEvent(self, event):
        index = self.logicalIndexAt(event.pos())
        if index >= 0:
            section_right = self.sectionViewportPosition(index) + self.sectionSize(index)
            if event.pos().x() >= section_right - GLYPH_WIDTH:
                self._open_menu(index, section_right)
                return  # consumed: don't also sort
        super().mousePressEvent(event)

    def _open_menu(self, column, section_right):
        model = self.model()
        title = model.headerData(column, Qt.Orientation.Horizontal,
                                 Qt.ItemDataRole.DisplayRole) or f"Column {column + 1}"
        menu = ColumnFilterMenu(self._proxy, column, str(title), self)
        menu.adjustSize()
        # Right-align the popup under the section, kept inside the window.
        x = min(section_right - menu.width(),
                self.window().width() - menu.width())
        point = self.mapToGlobal(self.rect().topLeft())
        menu.move(point.x() + max(x, 0), point.y() + self.height())
        menu.show()

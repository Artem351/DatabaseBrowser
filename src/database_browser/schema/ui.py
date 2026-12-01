"""Index list and editor for the Schema tab."""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTabWidget,
    QStackedWidget, QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from ..controller import ConnectionController
from ..errors import DatabaseBrowserError
from .export_ui import OP_EXPORT, ExportTab
from .models import Index, IndexColumn, SchemaSnapshot, TableInfo
from .repositories import SQLiteIndexRepository
from .services import SchemaManager
from .sql import create_index_sql
from .table_models import ColumnDef, TableDefinition, TableSnapshot
from .table_ui import TablesTab, describe_table
from .view_models import ViewDefinition, ViewSnapshot
from .view_ui import ViewsTab, describe_view


class IndexDialog(QDialog):
    """Collect an index definition without closing before SQLite accepts it."""

    submitted = pyqtSignal(object)

    def __init__(self, tables: tuple[TableInfo, ...], parent=None, index: Index | None = None):
        super().__init__(parent)
        self._tables = tables
        self._index = index
        self._busy = False
        self.setWindowTitle("Edit index" if index is not None else "Create index")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.resize(720, 620)

        self.table_combo = QComboBox()
        self.table_combo.setObjectName("index_table")
        self.table_combo.addItems([table.name for table in tables])
        self.name_edit = QLineEdit()
        self.name_edit.setObjectName("index_name")
        self.unique_check = QCheckBox("UNIQUE")
        self.unique_check.setToolTip("Reject duplicate combinations of the selected values.")
        form = QFormLayout()
        form.addRow("Table:", self.table_combo)
        form.addRow("Index name:", self.name_edit)
        form.addRow("", self.unique_check)

        self.columns_table = QTableWidget(0, 2)
        self.columns_table.setObjectName("index_columns")
        self.columns_table.setHorizontalHeaderLabels(["Column", "Direction"])
        self.columns_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.columns_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.columns_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.columns_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.columns_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.btn_up = QPushButton("Move up")
        self.btn_down = QPushButton("Move down")
        self.btn_up.clicked.connect(lambda: self._move_column(-1))
        self.btn_down.clicked.connect(lambda: self._move_column(1))
        order_buttons = QHBoxLayout()
        order_buttons.addWidget(self.btn_up)
        order_buttons.addWidget(self.btn_down)
        order_buttons.addStretch()

        self.preview_edit = QPlainTextEdit()
        self.preview_edit.setObjectName("index_sql_preview")
        self.preview_edit.setReadOnly(True)
        self.preview_edit.setMaximumHeight(130)
        self.validation_label = QLabel()
        self.validation_label.setObjectName("index_validation")
        self.validation_label.setWordWrap(True)
        self.validation_label.setStyleSheet("color: #b42318")
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel,
        )
        self.buttons.accepted.connect(self._submit)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(QLabel("Check columns to include. Their order follows the list."))
        layout.addWidget(self.columns_table, 1)
        layout.addLayout(order_buttons)
        layout.addWidget(QLabel("SQL preview"))
        layout.addWidget(self.preview_edit)
        layout.addWidget(self.validation_label)
        layout.addWidget(self.buttons)

        self.table_combo.currentIndexChanged.connect(self._show_columns)
        self.name_edit.textChanged.connect(self._update_preview)
        self.unique_check.toggled.connect(self._update_preview)
        self.columns_table.itemChanged.connect(self._update_preview)
        self.columns_table.currentCellChanged.connect(self._update_move_buttons)
        if index is not None:
            self.name_edit.setText(index.name)
            self.table_combo.setCurrentText(index.table_name)
            self.unique_check.setChecked(index.unique)
        self._show_columns()
        self.set_busy(False)

    def _show_columns(self, *_):
        name = self.table_combo.currentText()
        table = next((table for table in self._tables if table.name == name), None)
        rows = [(column, False, False) for column in table.columns] if table else []
        if self._index is not None and self._index.table_name == name:
            # Keep the stored key order, which can differ from the table's order.
            selected = {column.name for column in self._index.columns}
            rows = [(column.name, True, column.descending) for column in self._index.columns]
            rows.extend((column, False, False) for column in table.columns if column not in selected)
        self._fill_columns(rows)

    def _fill_columns(self, rows: list[tuple[str, bool, bool]], selected_row: int = -1):
        self.columns_table.blockSignals(True)
        self.columns_table.setRowCount(0)
        self.columns_table.setRowCount(len(rows))
        for row, (name, checked, descending) in enumerate(rows):
            item = QTableWidgetItem(name)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            self.columns_table.setItem(row, 0, item)
            direction = QComboBox()
            direction.addItems(["ASC", "DESC"])
            direction.setCurrentIndex(int(descending))
            direction.currentIndexChanged.connect(self._update_preview)
            self.columns_table.setCellWidget(row, 1, direction)
        self.columns_table.blockSignals(False)
        if selected_row >= 0:
            self.columns_table.setCurrentCell(selected_row, 0)
        self._update_preview()
        self._update_move_buttons()

    def _column_rows(self) -> list[tuple[str, bool, bool]]:
        rows = []
        for row in range(self.columns_table.rowCount()):
            item = self.columns_table.item(row, 0)
            direction = self.columns_table.cellWidget(row, 1)
            rows.append((item.text(), item.checkState() == Qt.CheckState.Checked, direction.currentIndex() == 1))
        return rows

    def _move_column(self, offset: int):
        row = self.columns_table.currentRow()
        target = row + offset
        rows = self._column_rows()
        if self._busy or row < 0 or not 0 <= target < len(rows):
            return
        rows[row], rows[target] = rows[target], rows[row]
        self._fill_columns(rows, target)

    def _update_move_buttons(self, *_):
        row = self.columns_table.currentRow()
        self.btn_up.setEnabled(not self._busy and row > 0)
        self.btn_down.setEnabled(not self._busy and 0 <= row < self.columns_table.rowCount() - 1)

    def get_index(self) -> Index:
        columns = tuple(IndexColumn(name, descending) for name, checked, descending in self._column_rows() if checked)
        return Index(
            # Existing names can contain leading/trailing spaces and must stay exact.
            name=self._index.name if self._index is not None else self.name_edit.text().strip(),
            table_name=self._index.table_name if self._index is not None else self.table_combo.currentText(),
            columns=columns, unique=self.unique_check.isChecked(),
        )

    def _update_preview(self, *_):
        index = self.get_index()
        if not index.name or not index.table_name or not index.columns:
            self.preview_edit.clear()
            return
        try:
            self.preview_edit.setPlainText(create_index_sql(index))
        except (DatabaseBrowserError, ValueError) as error:
            self.preview_edit.setPlainText(str(error))

    def _submit(self):
        if self._busy:
            return
        index = self.get_index()
        if not index.table_name:
            self.show_error("Choose a table.")
        elif not index.name:
            self.show_error("Enter an index name.")
            self.name_edit.setFocus()
        elif not index.columns:
            self.show_error("Select at least one column.")
            self.columns_table.setFocus()
        else:
            self.validation_label.clear()
            # The tab accepts the dialog only after the worker reports success.
            self.submitted.emit(index)

    def show_error(self, message: str):
        self.validation_label.setText(message)

    def set_busy(self, busy: bool):
        self._busy = busy
        for widget in (self.unique_check, self.columns_table, self.buttons):
            widget.setEnabled(not busy)
        self.table_combo.setEnabled(not busy and self._index is None)
        self.name_edit.setEnabled(not busy and self._index is None)
        self._update_move_buttons()

    def reject(self):
        # Closing the form while a write is running would hide its outcome.
        if not self._busy:
            super().reject()


class SchemaTab(QWidget):
    """Browse all schema objects and submit changes to the connection's worker."""

    def __init__(self, controller: ConnectionController, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.snapshot = SchemaSnapshot((), ())
        self.index_dialog: IndexDialog | None = None
        self._connection_key = None
        self._needs_refresh = False
        self._refresh_error: str | None = None
        self._schema_errors: dict[str, str] = {}

        self.active_label = QLabel("Connect a database to view its indexes.")
        self.active_label.setWordWrap(True)
        self.btn_refresh = QPushButton("Refresh")
        self.btn_create = QPushButton("Create index…")
        self.btn_edit = QPushButton("Edit index…")
        self.btn_delete = QPushButton("Delete index…")
        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_create.clicked.connect(self._new_index)
        self.btn_edit.clicked.connect(self._edit_index)
        self.btn_delete.clicked.connect(self._delete_index)
        buttons = QHBoxLayout()
        buttons.addWidget(self.btn_create)
        buttons.addWidget(self.btn_edit)
        buttons.addWidget(self.btn_delete)
        buttons.addWidget(self.btn_refresh)
        buttons.addStretch()
        self.indexes_list = QListWidget()
        self.indexes_list.setObjectName("indexes_list")
        self.indexes_list.currentItemChanged.connect(self._selection_changed)
        self.details_edit = QPlainTextEdit()
        self.details_edit.setObjectName("index_details")
        self.details_edit.setReadOnly(True)
        split = QSplitter()
        split.addWidget(self.indexes_list)
        split.addWidget(self.details_edit)
        split.setStretchFactor(1, 1)
        self.message_label = QLabel()
        self.message_label.setObjectName("schema_message")
        self.message_label.setWordWrap(True)
        self.indexes_page = QWidget()
        layout = QVBoxLayout(self.indexes_page)
        layout.addWidget(self.active_label)
        layout.addLayout(buttons)
        layout.addWidget(split, 1)
        layout.addWidget(self.message_label)
        self.tables_tab = TablesTab(controller)
        self.tables_tab.schema_changed.connect(self._tables_changed)
        self.views_tab = ViewsTab(controller)
        self.sections = QTabWidget()
        self.sections.addTab(self.tables_tab, "Tables")
        self.sections.addTab(self.views_tab, "Views")
        self.sections.addTab(self.indexes_page, "Indexes")
        self.export_tab = ExportTab(controller)
        self.sections.addTab(self.export_tab, "Export")
        self.sections.tabBar().hide()

        self.schema_tree = QTreeWidget()
        self.schema_tree.setObjectName("schema_tree")
        self.schema_tree.setHeaderHidden(True)
        self.schema_tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.schema_tree.currentItemChanged.connect(self._schema_selection_changed)

        self.schema_create = QPushButton("Create object…")
        self.schema_create.setObjectName("schema_create")
        self.schema_edit = QPushButton("Edit object…")
        self.schema_edit.setObjectName("schema_edit")
        self.schema_delete = QPushButton("Delete object…")
        self.schema_delete.setObjectName("schema_delete")
        self.schema_refresh = QPushButton("Refresh")
        self.schema_refresh.setObjectName("schema_refresh")
        self.schema_export = QPushButton("Export…")
        self.schema_export.setObjectName("schema_export")
        self.schema_create.clicked.connect(self._create_schema_object)
        self.schema_edit.clicked.connect(self._edit_schema_object)
        self.schema_delete.clicked.connect(self._delete_schema_object)
        self.schema_refresh.clicked.connect(self._refresh_schema_browser)
        self.schema_export.clicked.connect(self._select_export)
        schema_buttons = QHBoxLayout()
        for button in (
            self.schema_create, self.schema_edit, self.schema_delete,
            self.schema_refresh, self.schema_export,
        ):
            schema_buttons.addWidget(button)
        schema_buttons.addStretch()

        self.schema_title = QLabel("Connect a database to browse its schema.")
        self.schema_title.setObjectName("schema_title")
        self.schema_columns = QTableWidget(0, 3)
        self.schema_columns.setObjectName("schema_columns")
        self.schema_columns.setHorizontalHeaderLabels(["Column", "Type", "Constraints"])
        self.schema_columns.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.schema_columns.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.schema_columns.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.schema_columns.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.schema_columns.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.schema_definition = QPlainTextEdit()
        self.schema_definition.setObjectName("schema_definition")
        self.schema_definition.setReadOnly(True)
        self.schema_message = QLabel()
        self.schema_message.setObjectName("schema_message")
        self.schema_message.setWordWrap(True)
        self.schema_error_banner = QLabel()
        self.schema_error_banner.setObjectName("schema_error_banner")
        self.schema_error_banner.setWordWrap(True)
        self.schema_error_banner.setStyleSheet("color: #b00020;")
        self.schema_error_banner.hide()
        self.schema_detail_page = QWidget()
        detail_layout = QVBoxLayout(self.schema_detail_page)
        detail_layout.addWidget(self.schema_title)
        detail_layout.addWidget(self.schema_columns)
        detail_layout.addWidget(QLabel("Definition"))
        detail_layout.addWidget(self.schema_definition, 1)
        detail_layout.addWidget(self.schema_message)

        self.schema_details = QStackedWidget()
        self.schema_details.setObjectName("schema_details")
        self.schema_details.addWidget(self.schema_detail_page)
        self.schema_details.addWidget(self.sections)
        browser_split = QSplitter()
        browser_split.addWidget(self.schema_tree)
        browser_split.addWidget(self.schema_details)
        browser_split.setStretchFactor(1, 1)
        browser_split.setSizes([250, 600])
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addLayout(schema_buttons)
        outer.addWidget(self.schema_error_banner)
        outer.addWidget(browser_split)

        self.tables_tab.snapshot_changed.connect(self._schema_snapshot_changed)
        self.views_tab.snapshot_changed.connect(self._schema_snapshot_changed)

        controller.connection_changed.connect(self._connection_changed)
        controller.busy_changed.connect(self._set_busy)
        controller.operation_result.connect(self._operation_result)
        controller.operation_failed.connect(self._operation_failed)
        controller.operation_finished.connect(self._operation_finished)
        self._connection_changed(controller.active)
        self._set_busy(controller.busy)
        if self._needs_refresh and not controller.busy:
            self.refresh()

    def _schema_snapshot_changed(self, _snapshot):
        self._rebuild_schema_tree()

    @staticmethod
    def _tree_key(item: QTreeWidgetItem | None):
        return item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None

    def _rebuild_schema_tree(self):
        selected_key = self._tree_key(self.schema_tree.currentItem())
        self.schema_tree.blockSignals(True)
        self.schema_tree.clear()
        active = self.controller.active
        if active is None:
            self.schema_tree.blockSignals(False)
            self._show_schema_empty("Connect a database to browse its schema.")
            return

        root = QTreeWidgetItem([active.profile.name])
        root.setData(0, Qt.ItemDataRole.UserRole, ("database", active.profile.id))
        self.schema_tree.addTopLevelItem(root)
        groups = (
            ("table", "Tables", self.tables_tab.snapshot.tables),
            ("index", "Indexes", self.snapshot.indexes),
            ("view", "Views", self.views_tab.snapshot.views),
        )
        selected_item = None
        for kind, label, objects in groups:
            group = QTreeWidgetItem([f"{label} ({len(objects)})"])
            group.setData(0, Qt.ItemDataRole.UserRole, ("group", kind))
            root.addChild(group)
            for value in objects:
                item = QTreeWidgetItem([value.name])
                key = (kind, value.name)
                item.setData(0, Qt.ItemDataRole.UserRole, key)
                group.addChild(item)
                if key == selected_key:
                    selected_item = item
        export = QTreeWidgetItem(["Export"])
        export.setData(0, Qt.ItemDataRole.UserRole, ("export", ""))
        root.addChild(export)
        if selected_key == ("export", ""):
            selected_item = export
        root.setExpanded(True)
        for row in range(root.childCount()):
            root.child(row).setExpanded(True)
        self.schema_tree.blockSignals(False)
        self.schema_tree.setCurrentItem(selected_item or root)

    def _schema_selection_changed(self, current, _previous=None):
        key = self._tree_key(current)
        if key is not None and key[0] in {"table", "index", "view"}:
            self._sync_legacy_selection(*key)
        self._update_schema_actions()
        if key is None:
            self._show_schema_empty("Select a schema object.")
            return
        kind, name = key
        if kind == "export":
            self.sections.setCurrentWidget(self.export_tab)
            self.schema_details.setCurrentWidget(self.sections)
            return
        self.schema_details.setCurrentWidget(self.schema_detail_page)
        if kind == "table":
            value = next((item for item in self.tables_tab.snapshot.tables if item.name == name), None)
            if value is not None:
                self._show_table_definition(value)
                return
        elif kind == "index":
            value = next((item for item in self.snapshot.indexes if item.name == name), None)
            if value is not None:
                self._show_index_definition(value)
                return
        elif kind == "view":
            value = next((item for item in self.views_tab.snapshot.views if item.name == name), None)
            if value is not None:
                self._show_view_definition(value)
                return
        elif kind == "group":
            labels = {"table": "Tables", "index": "Indexes", "view": "Views"}
            counts = {
                "table": len(self.tables_tab.snapshot.tables),
                "index": len(self.snapshot.indexes),
                "view": len(self.views_tab.snapshot.views),
            }
            self._show_schema_empty(f"{labels[name]}: {counts[name]}")
            return
        self._show_schema_empty("Select a table, index, or view to inspect its definition.")

    @staticmethod
    def _select_list_value(widget: QListWidget, name: str):
        for row in range(widget.count()):
            item = widget.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == name:
                widget.setCurrentItem(item)
                return

    def _sync_legacy_selection(self, kind: str, name: str):
        if kind == "table":
            self._select_list_value(self.tables_tab.tables_list, name)
        elif kind == "index":
            self._select_list_value(self.indexes_list, name)
        elif kind == "view":
            self._select_list_value(self.views_tab.views_list, name)

    def _update_schema_actions(self):
        active = self.controller.active
        available = active is not None and not self.controller.busy and not self.controller._closing
        writable = available and not active.read_only
        key = self._tree_key(self.schema_tree.currentItem())
        kind, name = key if key is not None else (None, None)
        object_kind = name if kind == "group" else kind
        can_create = object_kind in {"table", "view"} or (
            object_kind == "index" and bool(self.snapshot.tables)
        )
        can_edit = False
        can_delete = False
        if kind == "table":
            table = next((item for item in self.tables_tab.snapshot.tables if item.name == name), None)
            can_edit = table is not None and table.editable
            can_delete = table is not None
        elif kind == "index":
            index = next((item for item in self.snapshot.indexes if item.name == name), None)
            can_edit = index is not None and index.can_edit
            can_delete = index is not None and index.is_user_created
        elif kind == "view":
            view = next((item for item in self.views_tab.snapshot.views if item.name == name), None)
            can_edit = view is not None and view.editable
            can_delete = view is not None
        self.schema_create.setEnabled(writable and can_create)
        self.schema_edit.setEnabled(writable and can_edit)
        self.schema_delete.setEnabled(writable and can_delete)
        self.schema_refresh.setEnabled(available)
        self.schema_export.setEnabled(available)
        self.schema_tree.setEnabled(not self.controller.busy)

    def _selected_object_kind(self):
        key = self._tree_key(self.schema_tree.currentItem())
        if key is None:
            return None
        return key[1] if key[0] == "group" else key[0]

    def _create_schema_object(self):
        if not self.schema_create.isEnabled():
            return
        kind = self._selected_object_kind()
        if kind == "table":
            self.tables_tab._new_table()
        elif kind == "index":
            self._new_index()
        elif kind == "view":
            self.views_tab._new_view()

    def _edit_schema_object(self):
        if not self.schema_edit.isEnabled():
            return
        kind = self._selected_object_kind()
        if kind == "table":
            self.tables_tab._edit_table()
        elif kind == "index":
            self._edit_index()
        elif kind == "view":
            self.views_tab._edit_view()

    def _delete_schema_object(self):
        if not self.schema_delete.isEnabled():
            return
        kind = self._selected_object_kind()
        if kind == "table":
            self.tables_tab._drop_table()
        elif kind == "index":
            self._delete_index()
        elif kind == "view":
            self.views_tab._drop_view()

    def _refresh_schema_browser(self):
        if not self.schema_refresh.isEnabled():
            return
        self.tables_tab._needs_refresh = True
        self._needs_refresh = True
        self.views_tab._needs_refresh = True
        self.tables_tab.refresh()

    def _select_export(self):
        if not self.schema_export.isEnabled():
            return
        root = self.schema_tree.topLevelItem(0)
        if root is not None:
            for row in range(root.childCount()):
                item = root.child(row)
                if self._tree_key(item) == ("export", ""):
                    self.schema_tree.setCurrentItem(item)
                    return

    def _show_schema_empty(self, title: str):
        self.schema_details.setCurrentWidget(self.schema_detail_page)
        self.schema_title.setText(title)
        self.schema_columns.clearContents()
        self.schema_columns.setRowCount(0)
        self.schema_definition.clear()
        self._set_schema_message()

    def _set_schema_message(self, object_message: str = ""):
        errors = [message for message in self._schema_errors.values() if message]
        self.schema_error_banner.setText("\n".join(errors))
        self.schema_error_banner.setVisible(bool(errors))
        self.schema_message.setText(object_message)

    @staticmethod
    def _column_constraints(column: ColumnDef) -> str:
        parts = []
        if column.primary_key:
            parts.append("PRIMARY KEY" + (" AUTOINCREMENT" if column.autoincrement else ""))
        if column.not_null:
            parts.append("NOT NULL")
        if column.unique:
            parts.append("UNIQUE")
        if column.default is not None:
            parts.append(f"DEFAULT {column.default}")
        return " · ".join(parts)

    def _fill_schema_columns(self, rows: list[tuple[str, str, str]]):
        self.schema_columns.clearContents()
        self.schema_columns.setRowCount(len(rows))
        for row, values in enumerate(rows):
            for column, value in enumerate(values):
                self.schema_columns.setItem(row, column, QTableWidgetItem(value))

    def _show_table_definition(self, table: TableDefinition):
        self.schema_title.setText(f"Table {table.name}")
        self._fill_schema_columns([
            (column.name, column.data_type or "(no type)", self._column_constraints(column))
            for column in table.columns
        ])
        self.schema_definition.setPlainText(describe_table(table))
        self._set_schema_message(table.reason or "")

    def _show_index_definition(self, index: Index):
        self.schema_title.setText(f"Index {index.name}")
        self._fill_schema_columns([
            (column.name, "", "DESC" if column.descending else "ASC")
            for column in index.columns
        ])
        columns = ", ".join(
            f"{column.name} {'DESC' if column.descending else 'ASC'}" for column in index.columns
        )
        lines = [
            f"Index: {index.name}",
            f"Table: {index.table_name}",
            f"Columns: {columns or '(expression or internal key)'}",
            f"Unique: {'yes' if index.unique else 'no'}",
        ]
        if index.sql:
            lines.extend(["", index.sql])
        self.schema_definition.setPlainText("\n".join(lines))
        self._set_schema_message()

    def _show_view_definition(self, view: ViewDefinition):
        self.schema_title.setText(f"View {view.name}")
        self._fill_schema_columns([(column, "", "") for column in view.columns])
        self.schema_definition.setPlainText(describe_view(view))
        self._set_schema_message(view.error or view.reason or "")

    def _connection_changed(self, active):
        key = (active.profile.id, active.file_path, active.read_only) if active else None
        if key != self._connection_key:
            self._connection_key = key
            self._needs_refresh = active is not None
            self._schema_errors.clear()
            self._show_snapshot(SchemaSnapshot((), ()))
            self.message_label.clear()
            self._refresh_error = None
            if self.index_dialog is not None:
                self.index_dialog.set_busy(False)
                self.index_dialog.reject()
        if active:
            mode = "read-only" if active.read_only else "read/write"
            self.active_label.setText(f"Indexes in {active.file_path} ({mode})")
        else:
            self.active_label.setText("Connect a database to view its indexes.")
        self._rebuild_schema_tree()

    def _set_busy(self, busy: bool):
        active = self.controller.active
        available = active is not None and not busy and not self.controller._closing
        self.btn_refresh.setEnabled(available)
        self.btn_create.setEnabled(available and not active.read_only and bool(self.snapshot.tables))
        selected = self.selected_index()
        self.btn_edit.setEnabled(
            available and not active.read_only and selected is not None and selected.can_edit
        )
        self.btn_edit.setToolTip("Table constraints and special index definitions cannot be edited in this form.")
        self.btn_delete.setEnabled(
            available and not active.read_only and selected is not None and selected.is_user_created
        )
        self.btn_delete.setToolTip("Table constraint indexes must be changed through UC-04.")
        self.indexes_list.setEnabled(not busy)
        if self.index_dialog is not None:
            self.index_dialog.set_busy(busy)
        self._update_schema_actions()

    def refresh(self):
        if self.controller.active is None or self.controller.busy or self.controller._closing:
            return False
        accepted = self.controller.submit_database_operation(
            "schema.refresh",
            lambda manager: SchemaManager(SQLiteIndexRepository(manager.executor.connection)).get_schema(),
        )
        if accepted:
            self._needs_refresh = False
        return accepted

    def _operation_finished(self, name: str, success: bool):
        if name == "connect" and success:
            # Reopening the same file can still reveal changes made elsewhere.
            self._needs_refresh = self.controller.active is not None
        if name in {"schema.delete", "schema.edit"} and not success:
            # Another application may have changed the schema since our last read.
            self._needs_refresh = self.controller.active is not None
        if name != "shutdown" and self._needs_refresh:
            self.refresh()

    def _operation_result(self, name: str, result):
        refresh_group = {
            "schema.table.refresh": "table",
            "schema.refresh": "index",
            "schema.view.refresh": "view",
        }.get(name)
        if refresh_group is not None:
            self._schema_errors.pop(refresh_group, None)
            self._set_schema_message()
        if name not in {"schema.refresh", "schema.create", "schema.delete", "schema.edit"}:
            return
        selected_name = None
        if name in {"schema.create", "schema.edit"} and self.index_dialog is not None:
            selected_name = self.index_dialog.get_index().name
        self._show_snapshot(result, selected_name)
        if name in {"schema.create", "schema.delete", "schema.edit"}:
            self._refresh_error = None
            verb = {"schema.create": "created", "schema.delete": "deleted", "schema.edit": "updated"}[name]
            message = f"Index {verb}."
            if result.in_transaction:
                message = f"Index {verb} in the current transaction. Commit it to save the change."
            self.message_label.setText(message)
            if name in {"schema.create", "schema.edit"} and self.index_dialog is not None:
                self.index_dialog.accept()
        elif self._refresh_error:
            self.message_label.setText(self._refresh_error)
            self._refresh_error = None
        elif result.indexes:
            self.message_label.setText(f"Indexes: {len(result.indexes)}")
        else:
            self.message_label.setText("No indexes in this database.")

    def _tables_changed(self):
        # Dropping or rebuilding a table changes its indexes and the table choices of the index form.
        self._needs_refresh = self.controller.active is not None
        # Views may read the changed table, so their definitions and health are read again too.
        self.views_tab.schema_outdated()

    def _operation_failed(self, name: str, message: str):
        refresh_group = {
            "schema.table.refresh": "table",
            "schema.refresh": "index",
            "schema.view.refresh": "view",
        }.get(name)
        if refresh_group is not None:
            self._schema_errors[refresh_group] = message
            self._set_schema_message()
        if not name.startswith("schema.") or name.startswith(("schema.table.", "schema.view.")):
            return
        if name == OP_EXPORT:
            return
        self.message_label.setText(message)
        if name in {"schema.delete", "schema.edit"}:
            self._refresh_error = message
        elif name == "schema.refresh":
            self._refresh_error = None
        if name in {"schema.create", "schema.edit"} and self.index_dialog is not None:
            self.index_dialog.show_error(message)

    def _show_snapshot(self, snapshot: SchemaSnapshot, selected_name: str | None = None):
        previous = self.selected_index()
        if selected_name is None and previous is not None:
            selected_name = previous.name
        self.snapshot = snapshot
        self.indexes_list.clear()
        for index in snapshot.indexes:
            suffix = " · UNIQUE" if index.unique else ""
            if not index.is_user_created:
                suffix += " · table constraint"
            item = QListWidgetItem(f"{index.name} — {index.table_name}{suffix}")
            item.setData(Qt.ItemDataRole.UserRole, index.name)
            self.indexes_list.addItem(item)
            if index.name == selected_name:
                self.indexes_list.setCurrentItem(item)
        if self.indexes_list.currentItem() is None and snapshot.indexes:
            self.indexes_list.setCurrentRow(0)
        self._selection_changed()
        self._rebuild_schema_tree()
        self._set_busy(self.controller.busy)

    def selected_index(self) -> Index | None:
        item = self.indexes_list.currentItem()
        if item is None:
            return None
        name = item.data(Qt.ItemDataRole.UserRole)
        return next((index for index in self.snapshot.indexes if index.name == name), None)

    def _selection_changed(self, *_):
        self._set_busy(self.controller.busy)
        index = self.selected_index()
        if index is None:
            self.details_edit.clear()
            return
        columns = ", ".join(
            f"{column.name} {'DESC' if column.descending else 'ASC'}" for column in index.columns
        )
        lines = [
            f"Index: {index.name}", f"Table: {index.table_name}",
            f"Columns: {columns or '(expression or internal key)'}",
            f"Unique: {'yes' if index.unique else 'no'}",
        ]
        if not index.is_user_created:
            lines.extend(["", "This index belongs to a table constraint. Change the table structure (UC-04) to modify it."])
        elif not index.can_edit:
            lines.extend(["", "This definition cannot be edited with the column form. Its original SQL is shown below."])
        if index.sql:
            lines.extend(["", index.sql])
        self.details_edit.setPlainText("\n".join(lines))

    def _new_index(self):
        if not self.btn_create.isEnabled():
            return
        self._open_index_dialog()

    def _edit_index(self):
        index = self.selected_index()
        if index is None or not self.btn_edit.isEnabled():
            return
        self._open_index_dialog(index)

    def _open_index_dialog(self, index: Index | None = None):
        if self.index_dialog is not None:
            self.index_dialog.raise_()
            self.index_dialog.activateWindow()
            return
        dialog = IndexDialog(self.snapshot.tables, self, index=index)
        self.index_dialog = dialog
        dialog.submitted.connect(self._alter_index if index is not None else self._create_index)
        dialog.finished.connect(lambda _: self._dialog_closed(dialog))
        dialog.open()

    def _dialog_closed(self, dialog: IndexDialog):
        if self.index_dialog is dialog:
            self.index_dialog = None
        dialog.deleteLater()

    def _create_index(self, index: Index):
        accepted = self.controller.submit_database_operation(
            "schema.create",
            lambda manager: SchemaManager(SQLiteIndexRepository(manager.executor.connection)).create_index(index),
        )
        if not accepted and self.index_dialog is not None:
            self.index_dialog.show_error("Another database operation is running. Try again when it finishes.")

    def _alter_index(self, index: Index):
        accepted = self.controller.submit_database_operation(
            "schema.edit",
            lambda manager: SchemaManager(SQLiteIndexRepository(manager.executor.connection)).alter_index(index),
        )
        if not accepted and self.index_dialog is not None:
            self.index_dialog.show_error("Another database operation is running. Try again when it finishes.")

    def _delete_index(self):
        index = self.selected_index()
        if index is None or not self.btn_delete.isEnabled():
            return
        answer = QMessageBox.question(
            self, "Delete index?",
            f'Delete index "{index.name}" from table "{index.table_name}"?\n\n'
            "The table and its rows will be kept.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.controller.submit_database_operation(
                "schema.delete",
                lambda manager: SchemaManager(SQLiteIndexRepository(manager.executor.connection)).delete_index(index.name),
            )

"""A different backend serves the same window and profile store."""

from PyQt6.QtWidgets import QDialog

from database_browser.backends import PreparedConnection
from database_browser.controller import ConnectionController
from database_browser.queries.models import PlanNode, QueryResult, QueryStatistics
from database_browser.schema import export_ui
from database_browser.schema.models import SchemaSnapshot, TableInfo
from database_browser.schema.table_models import (
    ColumnDef,
    TableDefinition,
    TableSnapshot,
)
from database_browser.schema.view_models import ViewSnapshot
from database_browser.ui import ConnectionDialog, MainWindow


class CatalogBackend:
    """In-memory catalog with no SQLite connection underneath the adapter."""

    file_path = None
    read_only = True

    def prepare_connection(self, file_path):
        assert file_path == "catalog://example"
        return PreparedConnection(file_path, "Sample catalog", lambda: setattr(self, "file_path", file_path), lambda: None)

    def disconnect(self):
        self.file_path = None

    def close_result(self):
        pass

    def queries(self):
        return self

    def execute_query(self, sql, *, chunk_size, cancellation):
        assert sql == "CATALOG COUNT" and self.file_path == "catalog://example"
        stats = QueryStatistics(0.1, 0.0, None, 1, 1, True, 0.0, None, False, False)
        return QueryResult("counter", ("total",), ((17,),), False, False, False, stats)

    def get_explain_plan(self, sql):
        assert sql == "CATALOG COUNT"
        return PlanNode("QUERY PLAN", children=[PlanNode("CATALOG READ", "Sample catalog")])

    def tables(self):
        return self

    def indexes(self):
        return self

    def views(self):
        return self

    def get_tables(self):
        return TableSnapshot((TableDefinition("catalog_items", (ColumnDef("label"),)),))

    def get_schema(self):
        return SchemaSnapshot((TableInfo("catalog_items", ("label",)),), ())

    def get_views(self):
        return ViewSnapshot(())

    def export_schema(self, destination, *, overwrite):
        destination.write_text("CATALOG catalog_items\n", encoding="utf-8")
        return destination


def test_registered_backend_serves_the_window_and_preserves_sqlite_profiles(qtbot, tmp_path, database_factory, monkeypatch):
    controller = ConnectionController(tmp_path / "settings.sqlite3", backends={"catalog": CatalogBackend()})
    window = MainWindow(controller)
    qtbot.addWidget(window)
    window.show()

    def operation(name, action):
        with qtbot.waitSignal(controller.operation_finished, check_params_cb=lambda operation, _: operation == name,
                              timeout=5000) as completed:
            action()
        assert completed.args == [name, True]
        qtbot.waitUntil(lambda: not controller.busy, timeout=5000)

    operation("connect", lambda: controller.create("SQLite sample", str(database_factory())))
    sqlite_profile = controller.active.profile

    def select_catalog(dialog):
        dialog.backend_type.setCurrentIndex(dialog.backend_type.findData("catalog"))
        dialog.path_edit.setText("catalog://example")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ConnectionDialog, "exec", select_catalog)
    operation("connect", window.database_tab.btn_new.click)
    assert controller.active.profile.name == "Sample catalog"
    assert controller.active.profile.dbms_type == "catalog"
    assert window.schema_tab.tables_tab.snapshot.tables[0].name == "catalog_items"

    sql = window.sql_tab
    window.tab_widget.setCurrentWidget(sql)
    sql.editor.setPlainText("CATALOG COUNT")
    operation("query.execute", sql.btn_run.click)
    assert sql.model.row_values(0) == (17,)
    operation("query.plan", sql.btn_explain.click)
    assert window.query_plan_tab.tree.topLevelItem(0).child(0).text(0) == "CATALOG READ"

    export = window.schema_tab.export_tab
    destination = tmp_path / "catalog.sql"
    monkeypatch.setattr(export_ui.QFileDialog, "getSaveFileName", lambda *_args, **_kwargs: (str(destination), ""))
    operation(export_ui.OP_EXPORT, export.btn_export.click)
    assert destination.read_text(encoding="utf-8") == "CATALOG catalog_items\n"

    operation("connect", lambda: controller.connect_saved(sqlite_profile.id))
    assert controller.active.profile == sqlite_profile
    assert window.schema_tab.tables_tab.snapshot.tables[0].name == "sample"
    with qtbot.waitSignal(controller.shutdown_complete, timeout=5000):
        window.close()

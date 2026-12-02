"""UC-02 acceptance tests for the unified Schema Browser."""

import sqlite3
from contextlib import closing

import pytest
from PyQt6.QtCore import Qt

from database_browser.controller import ConnectionController
from database_browser.schema.repositories import SQLiteIndexRepository
from database_browser.ui import MainWindow, NotificationManager


@pytest.fixture
def schema_database(tmp_path):
    path = tmp_path / "catalog.sqlite3"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript(
            """
            CREATE TABLE customers(
                id INTEGER PRIMARY KEY,
                email TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL DEFAULT 'active',
                CHECK (status IN ('active', 'disabled'))
            );
            CREATE INDEX ix_customers_status ON customers(status DESC);
            CREATE VIEW active_customers AS
                SELECT id, email FROM customers WHERE status = 'active';
            """
        )
    return path


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    errors = []
    monkeypatch.setattr(NotificationManager, "show_error", lambda parent, message: errors.append(message))
    controller = ConnectionController(tmp_path / "settings.sqlite3")
    widget = MainWindow(controller)
    widget.connection_errors = errors
    qtbot.addWidget(widget)
    widget.show()
    widget.tab_widget.setCurrentWidget(widget.schema_tab)
    with qtbot.waitSignal(controller.operation_finished, timeout=5000):
        controller.refresh()
    yield widget
    if not controller._closed:
        with qtbot.waitSignal(controller.shutdown_complete, timeout=5000):
            widget.close()


def open_database(qtbot, window, path):
    with qtbot.waitSignal(
        window.controller.operation_finished,
        timeout=5000,
        check_params_cb=lambda operation, success: operation == "connect",
    ) as result:
        window.controller.create("Catalog", str(path))
    assert result.args == ["connect", True]
    qtbot.waitUntil(
        lambda: (
            not window.controller.busy
            and bool(window.schema_tab.tables_tab.snapshot.tables)
            and bool(window.schema_tab.snapshot.indexes)
            and bool(window.schema_tab.views_tab.snapshot.views)
        ),
        timeout=5000,
    )


def child(parent, text):
    return next(
        (parent.child(row) for row in range(parent.childCount()) if parent.child(row).text(0) == text),
        None,
    )


def child_starting_with(parent, prefix):
    return next(
        (parent.child(row) for row in range(parent.childCount()) if parent.child(row).text(0).startswith(prefix)),
        None,
    )


def select(qtbot, tree, item):
    assert item is not None
    tree.setCurrentItem(item)
    qtbot.waitUntil(lambda: tree.currentItem() is item)


def test_uc02_connected_database_shows_grouped_objects_and_definitions(
    qtbot, window, schema_database,
):
    """Removing the unified tree or any required definition makes this fail."""
    open_database(qtbot, window, schema_database)
    browser = window.schema_tab
    tree = browser.schema_tree

    root = tree.topLevelItem(0)
    assert root.text(0) == "Catalog"
    tables = child(root, "Tables (1)")
    indexes = child(root, "Indexes (2)")
    views = child(root, "Views (1)")
    assert child(root, "Export") is not None

    select(qtbot, tree, child(tables, "customers"))
    assert browser.schema_columns.horizontalHeaderItem(0).text() == "Column"
    assert browser.schema_columns.item(0, 0).text() == "id"
    assert browser.schema_columns.item(0, 1).text() == "INTEGER"
    table_definition = browser.schema_definition.toPlainText()
    assert "PRIMARY KEY" in table_definition
    assert "CHECK" in table_definition
    assert "CREATE TABLE customers" in table_definition

    select(qtbot, tree, child(indexes, "ix_customers_status"))
    index_definition = browser.schema_definition.toPlainText()
    assert "Table: customers" in index_definition
    assert "status DESC" in index_definition

    select(qtbot, tree, child(views, "active_customers"))
    view_definition = browser.schema_definition.toPlainText()
    assert "SELECT id, email FROM customers WHERE status = 'active'" in view_definition
    assert browser.schema_columns.item(0, 0).text() == "id"
    assert browser.schema_columns.item(1, 0).text() == "email"

    assert browser.schema_message.text() == ""
    assert browser.schema_columns.editTriggers() == browser.schema_columns.EditTrigger.NoEditTriggers
    assert tree.selectionMode() == tree.SelectionMode.SingleSelection
    assert root.flags() & Qt.ItemFlag.ItemIsEnabled


def test_uc02_common_actions_follow_the_selected_object(qtbot, window, schema_database):
    """A wrong selection-to-action mapping opens the wrong editor or enables an invalid action."""
    open_database(qtbot, window, schema_database)
    browser = window.schema_tab
    root = browser.schema_tree.topLevelItem(0)
    tables = child_starting_with(root, "Tables")
    indexes = child_starting_with(root, "Indexes")
    views = child_starting_with(root, "Views")

    select(qtbot, browser.schema_tree, tables)
    assert browser.schema_create.isEnabled()
    assert not browser.schema_edit.isEnabled()
    assert not browser.schema_delete.isEnabled()
    qtbot.mouseClick(browser.schema_create, Qt.MouseButton.LeftButton)
    assert browser.tables_tab.table_dialog is not None
    browser.tables_tab.table_dialog.reject()

    select(qtbot, browser.schema_tree, child(tables, "customers"))
    assert browser.schema_edit.isEnabled() and browser.schema_delete.isEnabled()
    qtbot.mouseClick(browser.schema_edit, Qt.MouseButton.LeftButton)
    assert browser.tables_tab.table_dialog is not None
    browser.tables_tab.table_dialog.reject()

    select(qtbot, browser.schema_tree, child(indexes, "ix_customers_status"))
    assert browser.schema_edit.isEnabled() and browser.schema_delete.isEnabled()
    qtbot.mouseClick(browser.schema_edit, Qt.MouseButton.LeftButton)
    assert browser.index_dialog is not None
    browser.index_dialog.reject()

    select(qtbot, browser.schema_tree, child(views, "active_customers"))
    assert browser.schema_edit.isEnabled() and browser.schema_delete.isEnabled()
    qtbot.mouseClick(browser.schema_edit, Qt.MouseButton.LeftButton)
    assert browser.views_tab.view_dialog is not None
    browser.views_tab.view_dialog.reject()

    assert browser.schema_refresh.isEnabled()
    assert browser.schema_export.isEnabled()


def wait_for_schema_refresh(qtbot, browser):
    qtbot.waitUntil(
        lambda: (
            not browser.controller.busy
            and not browser._needs_refresh
            and not browser.tables_tab._needs_refresh
            and not browser.views_tab._needs_refresh
        ),
        timeout=5000,
    )


def test_uc02_empty_database_shows_empty_groups(qtbot, window, tmp_path):
    """Removing zero-count groups would hide the valid empty-schema state."""
    path = tmp_path / "empty.sqlite3"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("PRAGMA user_version=1")

    with qtbot.waitSignal(
        window.controller.operation_finished,
        timeout=5000,
        check_params_cb=lambda operation, success: operation == "connect",
    ):
        window.controller.create("Empty", str(path))
    wait_for_schema_refresh(qtbot, window.schema_tab)

    root = window.schema_tab.schema_tree.topLevelItem(0)
    assert root.text(0) == "Empty"
    assert child(root, "Tables (0)") is not None
    assert child(root, "Indexes (0)") is not None
    assert child(root, "Views (0)") is not None
    assert child(root, "Export") is not None


def test_uc02_metadata_error_is_reported_without_closing_connection(
    qtbot, window, schema_database, monkeypatch,
):
    """An index metadata failure must not discard readable tables, views, or the connection."""
    def fail_indexes(_repository):
        raise sqlite3.OperationalError("metadata unavailable")

    monkeypatch.setattr(SQLiteIndexRepository, "find_all", fail_indexes)
    with qtbot.waitSignal(
        window.controller.operation_finished,
        timeout=5000,
        check_params_cb=lambda operation, success: operation == "connect",
    ):
        window.controller.create("Catalog", str(schema_database))
    wait_for_schema_refresh(qtbot, window.schema_tab)

    browser = window.schema_tab
    assert browser.controller.active is not None
    assert browser.controller.active.profile.name == "Catalog"
    root = browser.schema_tree.topLevelItem(0)
    table = child(child_starting_with(root, "Tables"), "customers")
    view = child(child_starting_with(root, "Views"), "active_customers")
    assert child(root, "Indexes (0)") is not None
    select(qtbot, browser.schema_tree, table)
    assert "CREATE TABLE customers" in browser.schema_definition.toPlainText()
    select(qtbot, browser.schema_tree, view)
    assert "SELECT id, email" in browser.schema_definition.toPlainText()
    assert "metadata unavailable" in browser.schema_error_banner.text()
    select(qtbot, browser.schema_tree, child(root, "Export"))
    assert browser.schema_error_banner.isVisible()
    assert "metadata unavailable" in browser.schema_error_banner.text()


def test_uc02_read_only_connection_keeps_browsing_and_disables_mutations(
    qtbot, window, schema_database,
):
    """Read-only mode must never leave a common mutation action enabled."""
    open_database(qtbot, window, schema_database)

    def reopen_read_only(manager):
        manager.executor.connect({"file_path": str(schema_database), "read_only": True})

    with qtbot.waitSignal(
        window.controller.operation_finished,
        timeout=5000,
        check_params_cb=lambda operation, success: operation == "read-only",
    ):
        window.controller.submit_database_operation("read-only", reopen_read_only)
    qtbot.waitUntil(lambda: not window.controller.busy, timeout=5000)

    browser = window.schema_tab
    root = browser.schema_tree.topLevelItem(0)
    table = child(child_starting_with(root, "Tables"), "customers")
    select(qtbot, browser.schema_tree, table)
    assert "CREATE TABLE customers" in browser.schema_definition.toPlainText()
    assert not browser.schema_create.isEnabled()
    assert not browser.schema_edit.isEnabled()
    assert not browser.schema_delete.isEnabled()
    assert browser.schema_refresh.isEnabled()
    assert browser.schema_export.isEnabled()

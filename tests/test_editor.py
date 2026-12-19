"""SQL editing and appearance through the main window."""

import sqlite3
from contextlib import closing

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPalette, QTextCursor
from PyQt6.QtWidgets import QApplication, QLabel

from database_browser.controller import ConnectionController
from database_browser.ui import MainWindow


@pytest.fixture
def window(qtbot, tmp_path):
    widget = MainWindow(ConnectionController(tmp_path / "settings.sqlite3"))
    qtbot.addWidget(widget)
    widget.show()
    widget.tab_widget.setCurrentWidget(widget.sql_tab)
    yield widget
    if not widget.controller._closed:
        with qtbot.waitSignal(widget.controller.shutdown_complete, timeout=5000):
            widget.close()


def color_at(block, offset):
    for span in block.layout().formats():
        if span.start <= offset < span.start + span.length:
            return span.format.foreground().color()
    return None


def test_sql_highlighting_distinguishes_keywords_literals_and_multiline_comments(window, qtbot):
    editor = window.sql_tab.editor
    editor.setPlainText("select 'SELECT' /* FROM\nSELECT */ FROM books")
    first = editor.document().firstBlock()
    second = first.next()
    qtbot.waitUntil(lambda: color_at(first, 0) is not None)

    first_keyword = color_at(first, 0)
    assert first_keyword == color_at(second, 10)
    assert color_at(first, 8) != first_keyword
    assert color_at(first, 20) == color_at(second, 0)
    assert len({first_keyword.name(), color_at(first, 8).name(), color_at(second, 0).name()}) == 3


def test_typing_a_prefix_can_complete_a_sql_keyword(window, qtbot):
    editor = window.sql_tab.editor
    editor.setFocus()
    qtbot.keyClicks(editor, "sel")
    qtbot.waitUntil(lambda: QApplication.activePopupWidget() is not None)
    popup = QApplication.activePopupWidget()
    qtbot.keyClick(popup, Qt.Key.Key_Return)
    assert editor.toPlainText() == "SELECT"


def test_completion_quotes_a_table_name_from_the_connected_database(window, qtbot, database_factory):
    path = database_factory()
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute('CREATE TABLE "Sales 2026" (id INTEGER)')
    with qtbot.waitSignal(window.controller.operation_finished, timeout=5000):
        window.controller.create("Sales", str(path))
    qtbot.waitUntil(lambda: bool(window.schema_tab.tables_tab.snapshot.tables) and not window.controller.busy)

    editor = window.sql_tab.editor
    editor.setPlainText("SELECT * FROM ")
    editor.moveCursor(QTextCursor.MoveOperation.End)
    editor.setFocus()
    qtbot.keyClicks(editor, "sal")
    qtbot.waitUntil(lambda: QApplication.activePopupWidget() is not None)
    qtbot.keyClick(QApplication.activePopupWidget(), Qt.Key.Key_Return)
    assert editor.toPlainText() == 'SELECT * FROM "Sales 2026"'


def test_ctrl_enter_executes_sql_while_completion_is_open(window, qtbot, database_factory):
    with qtbot.waitSignal(window.controller.operation_finished, timeout=5000):
        window.controller.create("Sample", str(database_factory()))
    qtbot.waitUntil(lambda: not window.controller.busy)

    editor = window.sql_tab.editor
    editor.setPlainText("SELECT 42 ")
    editor.moveCursor(QTextCursor.MoveOperation.End)
    editor.setFocus()
    qtbot.keyClick(editor, Qt.Key.Key_Space, modifier=Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(lambda: QApplication.activePopupWidget() is not None)

    popup = QApplication.activePopupWidget()
    qtbot.keyClick(popup, Qt.Key.Key_Return, modifier=Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(lambda: window.sql_tab.model.rowCount() == 1)
    assert editor.toPlainText() == "SELECT 42 "
    assert window.sql_tab.model.row_values(0) == (42,)


def test_view_menu_switches_editor_between_dark_and_light(window, qtbot):
    view = next((action.menu() for action in window.menuBar().actions() if action.text() == "View"), None)
    assert view is not None
    actions = {action.text(): action for action in view.actions()}
    editor = window.sql_tab.editor

    actions["Dark theme"].trigger()
    assert actions["Dark theme"].isChecked()
    qtbot.waitUntil(lambda: editor.palette().color(QPalette.ColorRole.Base).lightness() < 70)
    editor.setPlainText("SELECT 1")
    qtbot.waitUntil(lambda: color_at(editor.document().firstBlock(), 0) is not None)
    dark_keyword = color_at(editor.document().firstBlock(), 0)

    actions["Light theme"].trigger()
    assert actions["Light theme"].isChecked()
    qtbot.waitUntil(lambda: editor.palette().color(QPalette.ColorRole.Base).lightness() > 200)
    assert color_at(editor.document().firstBlock(), 0) != dark_keyword


def test_saved_connections_heading_uses_the_active_theme_colors(window, qtbot):
    tab = window.database_tab
    window.tab_widget.setCurrentWidget(tab)
    heading = next(label for label in tab.findChildren(QLabel) if label.text() == "Saved connections")

    for theme in ("dark", "light"):
        window.theme_actions[theme].trigger()
        qtbot.waitUntil(lambda: tab.palette().windowText() == QApplication.palette().windowText())
        assert heading.palette().windowText() == tab.palette().windowText()

"""SQL text editing, highlighting, and completion."""

import re

from PyQt6.QtCore import QEvent, QModelIndex, Qt
from PyQt6.QtGui import (
    QColor,
    QFont,
    QKeySequence,
    QPalette,
    QShortcut,
    QStandardItem,
    QStandardItemModel,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
    QTextFormat,
)
from PyQt6.QtWidgets import QCompleter, QPlainTextEdit

_KEYWORDS = {
    "ABORT", "ACTION", "ADD", "AFTER", "ALL", "ALTER", "ANALYZE", "AND", "AS", "ASC", "ATTACH",
    "AUTOINCREMENT", "BEFORE", "BEGIN", "BETWEEN", "BY", "CASCADE", "CASE", "CAST", "CHECK", "COLLATE",
    "COLUMN", "COMMIT", "CONFLICT", "CONSTRAINT", "CREATE", "CROSS", "CURRENT_DATE", "CURRENT_TIME",
    "CURRENT_TIMESTAMP", "DATABASE", "DEFAULT", "DEFERRABLE", "DEFERRED", "DELETE", "DESC", "DETACH",
    "DISTINCT", "DO", "DROP", "EACH", "ELSE", "END", "ESCAPE", "EXCEPT", "EXCLUDE", "EXCLUSIVE", "EXISTS",
    "EXPLAIN", "FAIL", "FILTER", "FIRST", "FOLLOWING", "FOR", "FOREIGN", "FROM", "FULL", "GENERATED",
    "GLOB", "GROUP", "GROUPS", "HAVING", "IF", "IGNORE", "IMMEDIATE", "IN", "INDEX", "INDEXED",
    "INITIALLY", "INNER", "INSERT", "INSTEAD", "INTERSECT", "INTO", "IS", "ISNULL", "JOIN", "KEY", "LAST",
    "LEFT", "LIKE", "LIMIT", "MATCH", "MATERIALIZED", "NATURAL", "NO", "NOT", "NOTHING", "NOTNULL", "NULL",
    "NULLS", "OF", "OFFSET", "ON", "OR", "ORDER", "OUTER", "OVER", "PARTITION", "PLAN", "PRAGMA",
    "PRECEDING", "PRIMARY", "QUERY", "RAISE", "RANGE", "RECURSIVE", "REFERENCES", "REGEXP", "REINDEX",
    "RELEASE", "RENAME", "REPLACE", "RESTRICT", "RETURNING", "RIGHT", "ROLLBACK", "ROW", "ROWS",
    "SAVEPOINT", "SELECT", "SET", "TABLE", "TEMP", "TEMPORARY", "THEN", "TIES", "TO", "TRANSACTION",
    "TRIGGER", "UNBOUNDED", "UNION", "UNIQUE", "UPDATE", "USING", "VACUUM", "VALUES", "VIEW", "VIRTUAL",
    "WHEN", "WHERE", "WINDOW", "WITH", "WITHOUT",
}
_TOKEN = re.compile(
    r"--.*|/\*|['\"`\[]|0x[0-9a-f]+|[0-9]+(?:\.[0-9]*)?(?:e[+-]?[0-9]+)?|[^\W\d][\w$]*",
    re.IGNORECASE,
)
_IDENTIFIER = re.compile(r"[^\W\d][\w$]*")
_PREFIX = re.compile(r"(?<![\w$])[^\W\d][\w$]*$")
_SUFFIX = re.compile(r"[\w$]*")
_NON_BMP = re.compile(r"[^\u0000-\uffff]")
_DELIMITERS = (
    ("/*", "*/", "comment", False),
    ("'", "'", "string", True),
    ('"', '"', "identifier", True),
    ("`", "`", "identifier", True),
    ("[", "]", "identifier", False),
)
_OPENERS = {opening: state for state, (opening, _, _, _) in enumerate(_DELIMITERS, 1)}
_TOKEN_KIND = QTextFormat.Property.UserProperty


class SqlHighlighter(QSyntaxHighlighter):
    def __init__(self, document):
        super().__init__(document)
        self.formats = {}

    def apply_palette(self, palette):
        dark = palette.color(QPalette.ColorRole.Base).lightness() < 128
        colors = {
            "keyword": ("#164da6", "#8ab4ff"),
            "string": ("#14643b", "#9ad6a1"),
            "identifier": ("#824809", "#f3bf85"),
            "number": ("#743c97", "#d8a9ff"),
            "comment": ("#59677c", "#a4adbd"),
        }
        for kind, (light_color, dark_color) in colors.items():
            style = QTextCharFormat()
            style.setForeground(QColor(dark_color if dark else light_color))
            style.setProperty(_TOKEN_KIND, kind)
            if kind == "keyword":
                style.setFontWeight(QFont.Weight.DemiBold)
            self.formats[kind] = style
        self.rehighlight()

    def highlightBlock(self, text):
        offsets = None
        if _NON_BMP.search(text):
            #Qt counts UTF-16 code units, including two units for an emoji
            offsets = [0]
            for char in text:
                offsets.append(offsets[-1] + (2 if ord(char) > 0xFFFF else 1))

        def paint(start, end, kind):
            if offsets is not None:
                start, end = offsets[start], offsets[end]
            self.setFormat(start, end - start, self.formats[kind])

        def delimited(start, content_start, state):
            _, closer, kind, doubled = _DELIMITERS[state - 1]
            end = text.find(closer, content_start)
            while end >= 0 and doubled and text.startswith(closer * 2, end):
                end = text.find(closer, end + 2)
            if end < 0:
                self.setCurrentBlockState(state)
                end = len(text)
            else:
                end += len(closer)
            paint(start, end, kind)
            return end

        self.setCurrentBlockState(0)
        previous = self.previousBlockState()
        position = delimited(0, 0, previous) if previous > 0 else 0
        while token := _TOKEN.search(text, position):
            word = token.group()
            position = token.end()
            if state := _OPENERS.get(word):
                position = delimited(token.start(), position, state)
            elif word.startswith("--"):
                paint(token.start(), position, "comment")
            elif word[0].isdigit():
                paint(token.start(), position, "number")
            elif word.upper() in _KEYWORDS:
                paint(token.start(), position, "keyword")


class SqlEditor(QPlainTextEdit):
    def __init__(self):
        super().__init__()
        self.highlighter = SqlHighlighter(self.document())
        self.highlighter.apply_palette(self.palette())

        self._words = QStandardItemModel(self)
        self.completer = QCompleter(self._words, self)
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.completer.setWidget(self)
        self.completer.activated[QModelIndex].connect(self._insert_completion)
        self.set_schema_words(())
        shortcut = QShortcut(QKeySequence("Ctrl+Space"), self)
        shortcut.activated.connect(lambda: self._show_completion(0))

    def set_schema_words(self, words):
        self._words.clear()
        for word in sorted(_KEYWORDS):
            self._words.appendRow(QStandardItem(word))
        for name in sorted(set(words), key=str.casefold):
            item = QStandardItem(name)
            if not _IDENTIFIER.fullmatch(name) or name.upper() in _KEYWORDS:
                item.setData('"' + name.replace('"', '""') + '"', Qt.ItemDataRole.UserRole)
            self._words.appendRow(item)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and hasattr(self, "highlighter"):
            self.highlighter.apply_palette(self.palette())

    def keyPressEvent(self, event):
        popup = self.completer.popup()
        if popup.isVisible() and event.key() in (
            Qt.Key.Key_Enter, Qt.Key.Key_Return, Qt.Key.Key_Escape, Qt.Key.Key_Tab, Qt.Key.Key_Backtab,
        ) and not event.modifiers():
            #QCompleter handles these keys before the editor inserts them
            event.ignore()
            return
        super().keyPressEvent(event)
        text = event.text()
        if text and (text[-1].isalnum() or text[-1] in "_$"):
            self._show_completion(2)
        else:
            popup.hide()

    def _prefix(self):
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.KeepAnchor)
        match = _PREFIX.search(cursor.selectedText())
        return match.group() if match else ""

    def _show_completion(self, minimum):
        popup = self.completer.popup()
        prefix = self._prefix()
        cursor = self.textCursor()
        offset = cursor.positionInBlock()
        in_literal = any(
            span.start < offset <= span.start + span.length
            and span.format.property(_TOKEN_KIND) in {"comment", "string", "identifier"}
            for span in cursor.block().layout().formats()
        )
        if len(prefix) < minimum or in_literal or cursor.hasSelection():
            popup.hide()
            return
        self.completer.setCompletionPrefix(prefix)
        model = self.completer.completionModel()
        if model.rowCount() == 0:
            popup.hide()
            return
        popup.setCurrentIndex(model.index(0, 0))
        rect = self.cursorRect()
        rect.setWidth(max(180, popup.sizeHintForColumn(0) + popup.verticalScrollBar().sizeHint().width()))
        self.completer.complete(rect)

    def _insert_completion(self, index):
        text = index.data(Qt.ItemDataRole.UserRole) or index.data()
        cursor = self.textCursor()
        prefix = self._prefix()
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        suffix = _SUFFIX.match(cursor.selectedText()).group()
        cursor = self.textCursor()
        start = cursor.position() - len(prefix.encode("utf-16-le")) // 2
        cursor.setPosition(cursor.position() + len(suffix.encode("utf-16-le")) // 2)
        cursor.setPosition(start, QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(text)
        self.setTextCursor(cursor)

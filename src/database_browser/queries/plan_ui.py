"""Query Plan tab for the execution steps returned by SQLite"""

from html import escape

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QHeaderView, QLabel, QStyle, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..ui import NotificationManager
from .models import PlanNode
from .services import QueryManager

_PLAN_HINT = 'Use Explain Plan in SQL Editor'


class QueryPlanTab(QWidget):
    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self._connection = controller.active
        self.status_label = QLabel(_PLAN_HINT)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(['Operation', 'Details', 'Review'])
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)

        layout = QVBoxLayout(self)
        layout.addWidget(self.status_label)
        layout.addWidget(self.tree)
        controller.operation_result.connect(self._operation_result)
        controller.operation_failed.connect(self._operation_failed)
        controller.operation_finished.connect(self._operation_finished)

    def analyze(self, sql: str) -> bool:
        if not self.controller.submit_database_operation(
                'query.plan', lambda manager: QueryManager(manager.executor).get_explain_plan(sql)):
            return False
        self.tree.clear()
        self.status_label.setText('Analyzing SQL…')
        return True

    def display_plan(self, root: PlanNode):
        self.tree.clear()
        self.status_label.setText('' if root.children else 'No plan information')
        warning_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxWarning)
        pending = [(root, self.tree.invisibleRootItem())]
        while pending:
            node, parent = pending.pop()
            item = QTreeWidgetItem(parent, [
                node.operation, node.details, 'Review scan' if node.is_suboptimal else '',
            ])
            if node.details:
                item.setToolTip(1, f'<p>{escape(node.details)}</p>')
            if node.is_suboptimal:
                item.setIcon(2, warning_icon)
            pending.extend((child, item) for child in reversed(node.children))
        self.tree.expandAll()

    def _operation_result(self, name, root):
        if name == 'query.plan':
            self.display_plan(root)

    def _operation_failed(self, name, message):
        if name == 'query.plan':
            self.status_label.setText(message)
            NotificationManager.show_error(self, message)

    def _operation_finished(self, name, success):
        active = self.controller.active
        if active != self._connection or (name == 'connect' and success):
            self._connection = active
            self.tree.clear()
            self.status_label.setText(_PLAN_HINT)

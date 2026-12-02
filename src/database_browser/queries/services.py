"""Coordinate SQL execution, paging, query plans, and explicit transactions"""

import sqlite3
from threading import Event

from .errors import QueryError
from .models import PlanNode, QueryResult, TransactionResult

DEFAULT_CHUNK_SIZE = 500
_PLAN_OPERATIONS = (
    'SCAN', 'SEARCH', 'USE TEMP B-TREE', 'COMPOUND QUERY', 'LEFT-MOST SUBQUERY',
    'UNION ALL', 'UNION', 'MULTI-INDEX OR', 'CO-ROUTINE', 'MATERIALIZE',
    'CORRELATED SCALAR SUBQUERY', 'SCALAR SUBQUERY', 'BLOOM FILTER',
)


class QueryManager:
    def __init__(self, executor):
        self.executor = executor

    def execute_query(self, sql: str, *, chunk_size: int = DEFAULT_CHUNK_SIZE,
                      cancellation: Event | None = None) -> QueryResult:
        result = self.executor.execute(sql, chunk_size=chunk_size, cancellation=cancellation)
        return result.fetch_next_chunk(cancellation)

    def fetch_next_chunk(self, result_id: str, cancellation: Event | None = None) -> QueryResult:
        return self.executor.get_result(result_id).fetch_next_chunk(cancellation)

    def get_total_count(self, result_id: str, cancellation: Event | None = None) -> QueryResult:
        return self.executor.get_result(result_id).get_total_count(cancellation)

    def stop_viewing(self, result_id: str) -> QueryResult:
        result = self.executor.get_result(result_id)
        result.close()
        return result.snapshot()

    def get_explain_plan(self, sql: str) -> PlanNode:
        root = PlanNode('QUERY PLAN')
        nodes: dict[int, tuple[int, PlanNode]] = {}
        for row in self.executor.get_explain_plan(sql):
            if (not isinstance(row, tuple) or len(row) != 4
                    or not all(type(value) is int for value in row[:3])
                    or not isinstance(row[3], str)):
                raise QueryError('Invalid SQLite query plan: unsupported row format')
            node_id, parent_id, _, details = row
            if node_id <= 0:
                raise QueryError('Invalid SQLite query plan: invalid node ID')
            if node_id in nodes:
                raise QueryError('Invalid SQLite query plan: duplicate node ID')
            operation = next((label for label in _PLAN_OPERATIONS
                              if details == label or details.startswith(label + ' ')), 'STEP')
            review_scan = (
                operation == 'SCAN' and ' USING ' not in details
                and ' VIRTUAL TABLE INDEX ' not in details
                and not details.startswith(('SCAN (', 'SCAN SUBQUERY '))
                and not details.endswith((' CONSTANT ROW', ' CONSTANT ROWS'))
            )
            nodes[node_id] = parent_id, PlanNode(operation, details, review_scan)

        for node_id, (parent_id, node) in nodes.items():
            if parent_id == node_id or (parent_id != 0 and parent_id not in nodes):
                raise QueryError('Invalid SQLite query plan: invalid parent ID')
            parent = root if parent_id == 0 else nodes[parent_id][1]
            parent.children.append(node)

        #Each node has one parent, so a cycle cannot be reached from the root
        pending = root.children.copy()
        visited = 0
        while pending:
            node = pending.pop()
            visited += 1
            pending.extend(node.children)
        if visited != len(nodes):
            raise QueryError('Invalid SQLite query plan: cycle in parent links')
        return root

    def finish_transaction(self, *, commit: bool) -> TransactionResult:
        connection = self.executor.connection
        # Closing RETURNING finishes the statement, but never commits it by itself
        self.executor.close_result()
        try:
            if commit:
                connection.commit()
            else:
                connection.rollback()
        except sqlite3.Error as error:
            raise QueryError(f'Cannot {"commit" if commit else "roll back"}: {error}') from error
        return TransactionResult(connection.in_transaction, schema_changed=not commit)

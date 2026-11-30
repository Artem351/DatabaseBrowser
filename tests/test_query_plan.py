"""UC-15 plan trees and their effect on the active SQLite session"""

import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from database_browser.queries.errors import QueryError
from database_browser.queries.services import QueryManager


@pytest.fixture
def query_manager(manager, database_factory):
    manager.executor.connect({'file_path': str(database_factory())})
    return QueryManager(manager.executor)


def test_full_scan_and_index_search_in_a_read_only_database(manager, database_factory):
    path = database_factory()
    with closing(sqlite3.connect(path)) as connection:
        connection.execute('CREATE INDEX ix_sample_value ON sample(value)')
    manager.executor.connect({'file_path': str(path), 'read_only': True})
    queries = QueryManager(manager.executor)

    scan, = queries.get_explain_plan('\ufeff-- scan\n SELECT id FROM sample; -- end').children
    search, = queries.get_explain_plan("SELECT id FROM sample WHERE value = 'original'").children
    index_scan, = queries.get_explain_plan('SELECT value FROM sample ORDER BY value').children

    assert scan.operation == 'SCAN' and scan.is_suboptimal
    assert search.operation == 'SEARCH' and 'ix_sample_value' in search.details
    assert not search.is_suboptimal
    assert 'ix_sample_value' in index_scan.details and not index_scan.is_suboptimal


def test_explaining_update_keeps_data_transaction_and_open_result(query_manager):
    connection = query_manager.executor.connection
    connection.execute("INSERT INTO sample(value) VALUES ('pending')")
    try:
        result = query_manager.execute_query('SELECT value FROM sample ORDER BY id', chunk_size=1)
        plan = query_manager.get_explain_plan("UPDATE sample SET value = 'changed'")
        following = query_manager.fetch_next_chunk(result.result_id)

        assert plan.children and connection.in_transaction
        assert result.rows == (('original',),)
        assert following.rows == (('pending',),)
        assert connection.execute('SELECT value FROM sample ORDER BY id').fetchall() == [
            ('original',), ('pending',),
        ]
    finally:
        query_manager.executor.close_result()
        connection.rollback()


def test_statement_with_no_plan_returns_an_empty_root(query_manager):
    plan = query_manager.get_explain_plan("INSERT INTO sample(value) VALUES ('unused')")
    assert plan.operation == 'QUERY PLAN' and not plan.children
    assert query_manager.executor.connection.execute('SELECT count(*) FROM sample').fetchone() == (1,)


def test_pragma_is_rejected_before_sqlite_can_change_the_connection(query_manager):
    connection = query_manager.executor.connection
    with pytest.raises(QueryError, match='PRAGMA'):
        query_manager.get_explain_plan('-- setting\n PRAGMA foreign_keys = OFF')
    assert connection.execute('PRAGMA foreign_keys').fetchone() == (1,)


@pytest.mark.parametrize('sql', ['SELECT * FROM missing_table', 'SELECT 1; DELETE FROM sample'])
def test_explain_reports_sql_errors(query_manager, sql):
    with pytest.raises(QueryError, match='Cannot explain SQL'):
        query_manager.get_explain_plan(sql)


def test_tree_preserves_order_and_unknown_details_when_a_child_precedes_its_parent():
    rows = [
        (7, 2, 0, 'Future operation from SQLite'),
        (2, 0, 0, 'COMPOUND QUERY'),
        (8, 7, 0, 'SCAN sample'),
        (5, 2, 0, 'SCAN CONSTANT ROW'),
        (9, 0, 0, 'SCAN (subquery-1)'),
    ]
    queries = QueryManager(SimpleNamespace(get_explain_plan=lambda sql: rows))
    root = queries.get_explain_plan('SELECT 1')

    assert root.operation == 'QUERY PLAN'
    compound, subquery = root.children
    assert compound.operation == 'COMPOUND QUERY'
    unknown, constant = compound.children
    assert unknown.details == 'Future operation from SQLite'
    assert unknown.children[0].is_suboptimal
    assert not constant.is_suboptimal and not subquery.is_suboptimal


@pytest.mark.parametrize('rows', [
    [(1, 0, 0, 'SCAN sample'), (1, 0, 0, 'SCAN sample')],
    [(1, 9, 0, 'SCAN sample')],
    [(1, 1, 0, 'SCAN sample')],
    [(1, 2, 0, 'SCAN sample'), (2, 1, 0, 'SCAN sample')],
    [(1, 0, 'SCAN sample')],
    [(1, 0, 0, None)],
    [None],
    [(0, 1, 0, 'SCAN sample'), (1, 0, 0, 'COMPOUND QUERY')],
    [(-1, 0, 0, 'SCAN sample')],
], ids=[
    'duplicate', 'missing-parent', 'self-link', 'cycle', 'row-width', 'detail-type',
    'row-type', 'root-id', 'negative-id',
])
def test_bad_plan_rows_are_rejected(rows):
    queries = QueryManager(SimpleNamespace(get_explain_plan=lambda sql: rows))
    with pytest.raises(QueryError, match='Invalid SQLite query plan'):
        queries.get_explain_plan('SELECT 1')

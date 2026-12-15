"""Backend contract and the built-in SQLite adapter."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Protocol

from .errors import DatabaseConnectionError
from .queries.models import PlanNode, QueryResult, TransactionResult
from .queries.services import QueryManager
from .query_executor import QueryExecutor
from .schema.export import export_schema
from .schema.models import Index, SchemaSnapshot
from .schema.repositories import SQLiteIndexRepository
from .schema.services import SchemaManager
from .schema.table_models import TableDefinition, TableSnapshot
from .schema.table_repository import SQLiteTableRepository
from .schema.table_services import TableManager
from .schema.view_models import ViewDefinition, ViewSnapshot
from .schema.view_repository import SQLiteViewRepository
from .schema.view_services import ViewManager


@dataclass(frozen=True)
class PreparedConnection:
    """An open, validated connection that has yet to replace the current one."""

    file_path: str
    default_name: str
    activate: Callable[[], None]
    close: Callable[[], None]


class QueryOperations(Protocol):
    def execute_query(self, sql: str, *, chunk_size: int, cancellation: Event | None) -> QueryResult: ...
    def fetch_next_chunk(self, result_id: str, cancellation: Event | None) -> QueryResult: ...
    def get_total_count(self, result_id: str, cancellation: Event | None) -> QueryResult: ...
    def stop_viewing(self, result_id: str) -> QueryResult: ...
    def finish_transaction(self, *, commit: bool) -> TransactionResult: ...
    def get_explain_plan(self, sql: str) -> PlanNode: ...


class IndexOperations(Protocol):
    def get_schema(self) -> SchemaSnapshot: ...
    def create_index(self, index: Index) -> SchemaSnapshot: ...
    def alter_index(self, index: Index) -> SchemaSnapshot: ...
    def delete_index(self, name: str) -> SchemaSnapshot: ...


class TableOperations(Protocol):
    def get_tables(self) -> TableSnapshot: ...
    def create_table(self, definition: TableDefinition) -> TableSnapshot: ...
    def alter_table(self, definition: TableDefinition) -> TableSnapshot: ...
    def drop_table(self, name: str) -> TableSnapshot: ...


class ViewOperations(Protocol):
    def get_views(self) -> ViewSnapshot: ...
    def create_view(self, definition: ViewDefinition) -> ViewSnapshot: ...
    def alter_view(self, definition: ViewDefinition) -> ViewSnapshot: ...
    def drop_view(self, name: str) -> ViewSnapshot: ...


class DatabaseBackend(Protocol):
    """One backend instance per controller, with operations called in its worker."""

    @property
    def file_path(self) -> str | None: ...

    @property
    def read_only(self) -> bool: ...

    def prepare_connection(self, file_path: str) -> PreparedConnection: ...
    def disconnect(self) -> None: ...
    def close_result(self) -> None: ...
    def queries(self) -> QueryOperations: ...
    def indexes(self) -> IndexOperations: ...
    def tables(self) -> TableOperations: ...
    def views(self) -> ViewOperations: ...
    def export_schema(self, destination: Path, *, overwrite: bool) -> Path: ...


class SQLiteBackend:
    def __init__(self, executor: QueryExecutor, settings_path: Path | None):
        self.executor = executor
        self.settings_path = settings_path

    @property
    def file_path(self) -> str | None:
        return self.executor.file_path

    @property
    def read_only(self) -> bool:
        return self.executor.read_only

    def prepare_connection(self, file_path: str) -> PreparedConnection:
        if self.settings_path is not None:
            try:
                is_settings = Path(file_path).expanduser().resolve() == Path(self.settings_path).resolve()
            except (OSError, ValueError) as error:
                raise DatabaseConnectionError(f"Invalid database path: {error}") from error
            if is_settings:
                raise DatabaseConnectionError("The application profile storage cannot be opened as a user database.")
        prepared = self.executor.prepare_connection(file_path)
        return PreparedConnection(
            prepared.file_path, Path(prepared.file_path).stem,
            lambda: self.executor.activate(prepared), prepared.connection.close,
        )

    def disconnect(self) -> None:
        self.executor.disconnect()

    def close_result(self) -> None:
        self.executor.close_result()

    def queries(self) -> QueryManager:
        return QueryManager(self.executor)

    def indexes(self) -> SchemaManager:
        return SchemaManager(SQLiteIndexRepository(self.executor.connection))

    def tables(self) -> TableManager:
        return TableManager(SQLiteTableRepository(self.executor.connection))

    def views(self) -> ViewManager:
        return ViewManager(SQLiteViewRepository(self.executor.connection))

    def export_schema(self, destination: Path, *, overwrite: bool) -> Path:
        return export_schema(self.executor.connection, destination, overwrite=overwrite)

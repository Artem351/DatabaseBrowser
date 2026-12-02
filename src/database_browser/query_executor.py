"""Open, validate, and close the user database."""

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from threading import get_ident

from .errors import DatabaseConnectionError


@dataclass
class _PreparedConnection:
    """A validated connection that is not active yet."""

    connection: sqlite3.Connection
    file_path: str
    read_only: bool


class QueryExecutor:
    """Keep the open connection and restrict access to one thread."""

    def __init__(self):
        """Start without an open database or an assigned thread."""
        self._connection: sqlite3.Connection | None = None
        self._owner_thread: int | None = None
        self.file_path: str | None = None
        self.read_only = False
        self._result_set = None

    def _check_thread(self):
        """Remember the first calling thread and check later calls."""
        current = get_ident()
        if self._owner_thread is None:
            self._owner_thread = current
        elif self._owner_thread != current:
            raise DatabaseConnectionError("Database access must run in the owning worker thread.")

    @property
    def connection(self) -> sqlite3.Connection:
        """Return the connection for repositories in the same worker thread."""
        self._check_thread()
        if self._connection is None:
            raise DatabaseConnectionError("No database is connected.")
        return self._connection

    @property
    def is_connected(self) -> bool:
        """Return whether a connection is open."""
        return self._connection is not None

    def prepare_connection(self, file_path: str, *, read_only: bool = False) -> _PreparedConnection:
        """Validate a new file while keeping the current connection open."""
        self._check_thread()
        connection = None
        try:
            if not file_path.strip():
                raise DatabaseConnectionError("Select an existing SQLite database file.")
            path = Path(file_path).expanduser().resolve(strict=True)
            if not path.is_file():
                raise DatabaseConnectionError("The selected path is not a regular file.")
            # The .db extension proves nothing, so check the file header first.
            with path.open("rb") as source:
                if source.read(16) != b"SQLite format 3\x00":
                    raise DatabaseConnectionError("The file has no SQLite database header.")
            mode = "ro" if read_only else "rw"
            try:
                # The URI escapes spaces, #, and %. The rw mode never creates a missing file.
                connection = sqlite3.connect(path.as_uri() + f"?mode={mode}", uri=True, timeout=2)
            except sqlite3.OperationalError:
                if read_only:
                    raise
                # If writing is unavailable, try opening the database for reading.
                connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
                read_only = True
            # Check the whole structure; only the number of error messages is limited.
            check = connection.execute("PRAGMA integrity_check(1)").fetchall()
            if check != [("ok",)]:
                raise DatabaseConnectionError("SQLite integrity check failed: " + str(check))
            connection.execute("PRAGMA foreign_keys = ON")
            return _PreparedConnection(connection, str(path), read_only)
        except (OSError, ValueError, sqlite3.Error, DatabaseConnectionError) as error:
            if connection is not None:
                connection.close()
            if isinstance(error, DatabaseConnectionError):
                raise
            raise DatabaseConnectionError(f"Cannot open SQLite database: {error}") from error

    def activate(self, prepared: _PreparedConnection) -> None:
        """Close the old connection and activate the validated one."""
        self._check_thread()
        # If closing fails, the fields stay unchanged and the previous session remains.
        self.disconnect()
        self._connection = prepared.connection
        self.file_path = prepared.file_path
        self.read_only = prepared.read_only

    def connect(self, config: dict) -> None:
        """Open the file from the settings and switch to it."""
        prepared = self.prepare_connection(config["file_path"], read_only=config.get("read_only", False))
        try:
            self.activate(prepared)
        except Exception:
            prepared.connection.close()
            raise

    def disconnect(self) -> None:
        """Close the database if there is no pending transaction."""
        self._check_thread()
        if self._connection is not None:
            if self._connection.in_transaction:
                # An automatic rollback here could silently discard changes.
                raise DatabaseConnectionError("Finish or roll back the active transaction before disconnecting.")
            self.close_result()
            try:
                self._connection.close()
            except sqlite3.Error as error:
                raise DatabaseConnectionError(f"Cannot close database: {error}") from error
        self._connection = None
        self.file_path = None
        self.read_only = False

    def execute(self, sql: str, *, chunk_size: int = 500, cancellation=None):
        """Execute one statement and keep its result in the owning worker"""
        from .queries.errors import QueryError
        from .queries.result_set import ResultSet
        from .queries.sql import statement_body

        connection = self.connection
        if not isinstance(chunk_size, int) or isinstance(chunk_size, bool) or not 1 <= chunk_size <= 5000:
            raise QueryError('Batch size must be between 1 and 5000')
        statement_body(sql)
        self.close_result()
        self._result_set = ResultSet(connection, sql, chunk_size, cancellation)
        return self._result_set

    def get_explain_plan(self, sql: str) -> list[tuple[int, int, int, str]]:
        from .queries.errors import QueryError
        from .queries.sql import first_keyword, statement_body

        statement = statement_body(sql.lstrip('\ufeff'))
        keyword = first_keyword(statement)
        #PRAGMA can change connection settings while SQLite prepares the statement
        if keyword not in {'SELECT', 'WITH', 'VALUES', 'INSERT', 'REPLACE', 'UPDATE', 'DELETE'}:
            raise QueryError(f'Cannot explain SQL: {keyword} is not supported by Query Plan')
        try:
            with closing(self.connection.execute('EXPLAIN QUERY PLAN ' + statement)) as cursor:
                return cursor.fetchall()
        except (sqlite3.Error, ValueError) as error:
            raise QueryError(f'Cannot explain SQL: {error}') from error

    def get_result(self, result_id: str):
        """Refuse requests from a replaced result or a previous connection"""
        from .queries.errors import QueryError

        self._check_thread()
        if self._result_set is None or self._result_set.result_id != result_id:
            raise QueryError('This result is no longer active; run the query again')
        return self._result_set

    def close_result(self):
        self._check_thread()
        if self._result_set is not None:
            self._result_set.close()
            self._result_set = None


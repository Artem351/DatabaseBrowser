"""Use cases for connecting, editing, and deleting profiles."""

from collections.abc import Mapping
from dataclasses import replace

from .backends import DatabaseBackend, PreparedConnection, SQLiteBackend
from .errors import DatabaseConnectionError, ProfileNotFoundError
from .models import ActiveConnection, ConnectionProfile
from .query_executor import QueryExecutor
from .repositories import IConnectionProfileRepository


class ConnectionManager:
    """Implement UC-01, UC-16, and UC-17 without depending on Qt."""

    def __init__(
        self, repository: IConnectionProfileRepository, executor: QueryExecutor | None = None,
        *, backends: Mapping[str, DatabaseBackend] | None = None,
    ):
        """Receive the profile repository and connection handler."""
        self.repository = repository
        self.executor = executor or QueryExecutor()
        sqlite = SQLiteBackend(self.executor, getattr(repository, "storage_path", None))
        self._backends: dict[str, DatabaseBackend] = {"sqlite": sqlite, **(backends or {})}
        self.backend = self._backends["sqlite"]
        self._active_profile: ConnectionProfile | None = None

    @property
    def active_connection(self) -> ActiveConnection | None:
        """Return the actual open database state, not the latest saved profile."""
        file_path = self.backend.file_path
        if file_path is None or self._active_profile is None:
            return None
        return ActiveConnection(self._active_profile, file_path, self.backend.read_only)

    def list_connections(self) -> list[ConnectionProfile]:
        """Return the profile list for the Database tab."""
        return self.repository.find_all()

    def _prepare(self, profile: ConnectionProfile) -> tuple[DatabaseBackend, PreparedConnection]:
        backend = self._backends.get(profile.dbms_type)
        if backend is None:
            raise DatabaseConnectionError(f"Unsupported database type: {profile.dbms_type}.")
        return backend, backend.prepare_connection(profile.file_path)

    def _activate(self, backend: DatabaseBackend, prepared: PreparedConnection) -> None:
        try:
            prepared.activate()
        except Exception:
            prepared.close()
            raise
        if backend is not self.backend:
            try:
                self.backend.disconnect()
            except Exception:
                backend.disconnect()
                raise
            self.backend = backend

    def verify_file(self, file_path: str, dbms_type: str = "sqlite") -> str:
        """Validate a location without switching the current connection."""
        _, prepared = self._prepare(ConnectionProfile(None, "", file_path, dbms_type))
        prepared.close()
        return prepared.file_path

    def create_connection(self, profile: ConnectionProfile) -> ConnectionProfile:
        """UC-01: validate the database, save its profile, and open the connection."""
        backend, prepared = self._prepare(profile)
        try:
            saved = next((item for item in self.repository.find_all()
                          if item.file_path == prepared.file_path and item.dbms_type == profile.dbms_type), None)
            if saved is None:
                saved = self.repository.save(replace(
                    profile, id=None, file_path=prepared.file_path,
                    name=profile.name.strip() or prepared.default_name,
                ))
        except Exception:
            prepared.close()
            raise
        self._activate(backend, prepared)
        self._active_profile = saved
        return saved

    def connect_saved(self, profile_id: int) -> ConnectionProfile:
        """Open a saved profile and validate its file again."""
        profile = self.repository.find_by_id(profile_id)
        backend, prepared = self._prepare(profile)
        self._activate(backend, prepared)
        self._active_profile = profile
        return profile

    def edit_connection(self, profile: ConnectionProfile) -> ConnectionProfile:
        """UC-16: validate the new file and update the saved settings."""
        if profile.id is None:
            raise ProfileNotFoundError("Select a saved connection to edit.")
        self.repository.find_by_id(profile.id)
        _, prepared = self._prepare(profile)
        prepared.close()
        changed = replace(profile, file_path=prepared.file_path, name=profile.name.strip() or prepared.default_name)
        # Editing the record does not switch the connection that is already open.
        return self.repository.update(changed)

    def delete_connection(self, profile_id: int) -> None:
        """UC-17: close the matching connection and delete the profile record."""
        self.repository.find_by_id(profile_id)
        active = self.active_connection
        if active is not None and active.profile.id == profile_id:
            self.disconnect()
        # If deleting the record fails, the connection is already closed; report the actual state to the UI.
        self.repository.delete(profile_id)

    def disconnect(self) -> None:
        """Close the connection and clear the current session data."""
        self.backend.disconnect()
        self._active_profile = None

    def close(self) -> None:
        """Release the connection when the application exits."""
        self.disconnect()


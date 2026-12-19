"""Application setup and saved connection directory selection."""

import argparse
import sys
from collections.abc import Mapping
from pathlib import Path

from PyQt6.QtCore import QStandardPaths
from PyQt6.QtWidgets import QApplication

from .backends import DatabaseBackend
from .controller import ConnectionController
from .cpu_limit import limit_cpu_usage
from .ui import MainWindow


def main(*, backends: Mapping[str, DatabaseBackend] | None = None) -> int:
    """Create the controller and window, then start the Qt event loop."""
    parser = argparse.ArgumentParser(description="Database Browser for SQLite")
    parser.add_argument("--data-dir", type=Path, help="Override the directory for saved connection profiles")
    args = parser.parse_args()
    app = QApplication(sys.argv[:1])
    app.setOrganizationName("DatabaseBrowser")
    app.setApplicationName("DatabaseBrowser")
    data_dir = args.data_dir or Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))
    controller = ConnectionController(data_dir / "settings.sqlite3", backends=backends)
    window = MainWindow(controller)
    try:
        limit_cpu_usage(30)
    except OSError as error:
        window.statusBar().showMessage(f"Windows CPU limit unavailable: {error}")
    window.show()
    controller.refresh()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

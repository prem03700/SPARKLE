"""Consistent SQLite backup and verified restore utilities."""

from __future__ import annotations

import os
import sqlite3
import tempfile
from pathlib import Path


class BackupError(RuntimeError):
    """Raised when a database backup or restore cannot be verified."""


def verify_database(path: str | Path) -> None:
    source = Path(path)
    if not source.is_file():
        raise BackupError(f"database file does not exist: {source}")
    try:
        with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as connection:
            result = connection.execute("PRAGMA integrity_check").fetchone()
            if not result or result[0] != "ok":
                raise BackupError(
                    f"SQLite integrity check failed: {result[0] if result else 'no result'}"
                )
    except sqlite3.DatabaseError as exc:
        raise BackupError(f"database verification failed: {exc}") from exc


def backup_database(source: str | Path, destination: str | Path) -> Path:
    """Create a consistent online backup using SQLite's backup API."""
    source_path, destination_path = Path(source), Path(destination)
    if source_path.resolve() == destination_path.resolve():
        raise BackupError("backup destination must differ from source")
    verify_database(source_path)
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{destination_path.name}.", suffix=".tmp", dir=destination_path.parent
    )
    os.close(fd)
    temporary_path = Path(temporary_name)
    try:
        with (
            sqlite3.connect(source_path) as source_db,
            sqlite3.connect(temporary_path) as backup_db,
        ):
            source_db.backup(backup_db)
        os.chmod(temporary_path, 0o600)
        verify_database(temporary_path)
        os.replace(temporary_path, destination_path)
        os.chmod(destination_path, 0o600)
        return destination_path
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise


def restore_database(backup: str | Path, destination: str | Path) -> Path:
    """Verify a backup, then atomically replace the destination database file."""
    backup_path, destination_path = Path(backup), Path(destination)
    verify_database(backup_path)
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{destination_path.name}.", suffix=".restore", dir=destination_path.parent
    )
    os.close(fd)
    temporary_path = Path(temporary_name)
    try:
        with (
            sqlite3.connect(f"file:{backup_path}?mode=ro", uri=True) as source_db,
            sqlite3.connect(temporary_path) as destination_db,
        ):
            source_db.backup(destination_db)
        verify_database(temporary_path)
        os.chmod(temporary_path, 0o600)
        os.replace(temporary_path, destination_path)
        os.chmod(destination_path, 0o600)
        return destination_path
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise

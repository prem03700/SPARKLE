import sqlite3

import pytest

from sparkle.db.backup import BackupError, backup_database, restore_database, verify_database


def make_database(path, value):
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE IF NOT EXISTS sample (value TEXT NOT NULL)")
        connection.execute("DELETE FROM sample")
        connection.execute("INSERT INTO sample(value) VALUES (?)", (value,))


def read_value(path):
    with sqlite3.connect(path) as connection:
        return connection.execute("SELECT value FROM sample").fetchone()[0]


def test_backup_and_restore_round_trip(tmp_path):
    source = tmp_path / "source.db"
    snapshot = tmp_path / "backups" / "snapshot.db"
    restored = tmp_path / "restored.db"
    make_database(source, "durable-data")

    assert backup_database(source, snapshot) == snapshot
    make_database(restored, "overwritten-data")
    assert restore_database(snapshot, restored) == restored
    assert read_value(restored) == "durable-data"
    verify_database(restored)
    assert snapshot.stat().st_mode & 0o777 == 0o600


def test_backup_rejects_corrupt_database(tmp_path):
    corrupt = tmp_path / "corrupt.db"
    corrupt.write_bytes(b"not a sqlite database")
    with pytest.raises(BackupError):
        backup_database(corrupt, tmp_path / "backup.db")


def test_backup_destination_cannot_overwrite_source(tmp_path):
    source = tmp_path / "source.db"
    make_database(source, "keep-me")
    with pytest.raises(BackupError):
        backup_database(source, source)
    assert read_value(source) == "keep-me"

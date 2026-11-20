from sparkle.db.session import engine


def test_sqlite_connection_enforces_foreign_keys_and_busy_timeout() -> None:
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        assert connection.exec_driver_sql("PRAGMA busy_timeout").scalar_one() == 10000

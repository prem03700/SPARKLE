"""Shared fixtures: every test gets its own migrated SQLite file. Nothing touches data/sparkle.db."""

from pathlib import Path

import pytest
from alembic.config import Config

from alembic import command
from sparkle.common.db import build_engine, build_session_factory

BACKEND_ROOT = Path(__file__).resolve().parents[2]


def migrate(db_path: Path, revision: str = "head") -> str:
    url = f"sqlite:///{db_path}"
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.attributes["database_url"] = url
    command.upgrade(config, revision)
    return url


@pytest.fixture
def db_path(tmp_path) -> Path:
    path = tmp_path / "sparkle.db"
    migrate(path)
    return path


@pytest.fixture
def engine(db_path):
    eng = build_engine(f"sqlite:///{db_path}")
    yield eng
    eng.dispose()


@pytest.fixture
def session_factory(engine):
    return build_session_factory(engine)

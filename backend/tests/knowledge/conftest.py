"""Each Knowledge Engine test uses an isolated migrated SQLite database."""

from pathlib import Path
import pytest
from alembic.config import Config
from alembic import command
from sparkle.common.db import build_engine, build_session_factory

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "knowledge.sqlite"
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["database_url"] = f"sqlite:///{path}"
    command.upgrade(cfg, "head")
    return path


@pytest.fixture
def engine(db_path):
    value = build_engine(f"sqlite:///{db_path}")
    yield value
    value.dispose()


@pytest.fixture
def session_factory(engine):
    return build_session_factory(engine)

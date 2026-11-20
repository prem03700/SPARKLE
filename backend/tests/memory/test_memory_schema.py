import os
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

import sparkle.memory.models  # noqa: F401  (registers tables on Base.metadata)
from alembic import command
from sparkle.db.base import Base

BACKEND_ROOT = Path(__file__).resolve().parents[2]


def _orm_tables(prefix):
    return {n: t for n, t in Base.metadata.tables.items() if n.startswith(prefix)}


def test_migrated_schema_matches_orm_models(engine):
    inspector = inspect(engine)
    migrated = {n for n in inspector.get_table_names() if n.startswith("mem_") and n != "mem_fts"}
    orm = _orm_tables("mem_")
    assert migrated >= set(orm), f"missing tables: {set(orm) - migrated}"
    for name, table in orm.items():
        db_cols = {c["name"]: c for c in inspector.get_columns(name)}
        assert set(db_cols) == {c.name for c in table.columns}, f"column drift in {name}"
        for col in table.columns:
            assert db_cols[col.name]["nullable"] == col.nullable or col.primary_key, (
                f"nullability drift in {name}.{col.name}"
            )
        db_idx = {i["name"] for i in inspector.get_indexes(name)}
        orm_idx = {i.name for i in table.indexes}
        assert orm_idx <= db_idx, f"index drift in {name}: {orm_idx - db_idx}"
        orm_checks = {c.name for c in table.constraints if c.__class__.__name__ == "CheckConstraint"}
        db_checks = {c["name"] for c in inspector.get_check_constraints(name)}
        assert orm_checks <= db_checks, f"check-constraint drift in {name}: {orm_checks - db_checks}"


def test_fts_table_exists_and_works(engine):
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO mem_fts(rowid, content) VALUES (1, 'prefers dark mode')"))
        rows = conn.execute(text("SELECT rowid FROM mem_fts WHERE mem_fts MATCH '\"prefer\"'")).all()
    assert [r[0] for r in rows] == [1]  # porter stemming: prefers -> prefer


def test_check_constraints_reject_illegal_values(engine):
    base = (
        "INSERT INTO mem_memories(memory_id,category,scope,status,sensitivity,confidence,"
        "created_by,created_at,updated_at) VALUES ('m1','{c}','global','{s}','normal',{f},"
        "'user:local','t','t')"
    )
    with engine.begin() as conn:
        conn.execute(text(base.format(c="semantic", s="active", f=0.5)))
    for kwargs in (
        {"c": "gossip", "s": "active", "f": 0.5},
        {"c": "semantic", "s": "bogus", "f": 0.5},
        {"c": "semantic", "s": "active", "f": 1.5},
    ):
        with pytest.raises(Exception, match="CHECK|constraint"), engine.begin() as conn:
            conn.execute(text(base.format(**kwargs).replace("'m1'", "'m2'")))


def test_active_grant_uniqueness_is_partial(engine):
    ins = (
        "INSERT INTO mem_agent_grants(grant_id,agent_id,scope,categories,max_sensitivity,can_read,"
        "can_propose,created_by,created_at,revoked_at) VALUES ('{g}','research','global',"
        "'semantic','normal',1,0,'user:local','t',{r})"
    )
    with engine.begin() as conn:
        conn.execute(text(ins.format(g="g1", r="NULL")))
        conn.execute(text(ins.format(g="g2", r="'2026-01-01'")))  # revoked duplicates are fine
    with pytest.raises(Exception, match="UNIQUE"), engine.begin() as conn:
        conn.execute(text(ins.format(g="g3", r="NULL")))


def test_foreign_keys_are_enforced(engine):
    with pytest.raises(Exception, match="FOREIGN KEY"), engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO mem_versions(version_id,memory_id,version_no,confidence,change_kind,"
                "created_by,created_at) VALUES ('v','ghost',1,0.5,'create','u','t')"
            )
        )


def _config(path):
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.attributes["database_url"] = f"sqlite:///{path}"
    return cfg


def test_downgrade_refuses_without_explicit_override(db_path, monkeypatch):
    monkeypatch.delenv("SPARKLE_ALLOW_DESTRUCTIVE_DOWNGRADE", raising=False)
    with pytest.raises(RuntimeError, match="Knowledge Engine source content|irreversibly deletes personal memory"):
        command.downgrade(_config(db_path), "0003_worker_leases")
    engine = create_engine(f"sqlite:///{db_path}")
    names = set(inspect(engine).get_table_names())
    assert "mem_memories" in names and "know_sources" in names  # nothing was dropped
    engine.dispose()


def test_downgrade_with_override_then_upgrade_again(db_path, monkeypatch):
    monkeypatch.setenv("SPARKLE_ALLOW_DESTRUCTIVE_DOWNGRADE", "1")
    command.downgrade(_config(db_path), "0003_worker_leases")
    engine = create_engine(f"sqlite:///{db_path}")
    names = set(inspect(engine).get_table_names())
    assert not {n for n in names if n.startswith("mem_")}
    engine.dispose()
    monkeypatch.delenv("SPARKLE_ALLOW_DESTRUCTIVE_DOWNGRADE")
    command.upgrade(_config(db_path), "head")
    engine = create_engine(f"sqlite:///{db_path}")
    assert "mem_memories" in inspect(engine).get_table_names()
    engine.dispose()
    assert os.environ.get("SPARKLE_ALLOW_DESTRUCTIVE_DOWNGRADE") is None

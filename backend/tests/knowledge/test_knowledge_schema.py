import sparkle.knowledge.models  # noqa: F401
from sqlalchemy import inspect
from sparkle.db.base import Base


def test_knowledge_models_match_migrated_schema(engine):
    inspector = inspect(engine)
    tables = {
        name
        for name in inspector.get_table_names()
        if name.startswith("know_") and name != "know_fts" and not name.startswith("know_fts_")
    }
    models = {
        name: table for name, table in Base.metadata.tables.items() if name.startswith("know_")
    }
    assert tables == set(models)
    for name, table in models.items():
        columns = {item["name"] for item in inspector.get_columns(name)}
        assert columns == {column.name for column in table.columns}, name
        indexes = {item["name"] for item in inspector.get_indexes(name)}
        assert {index.name for index in table.indexes} <= indexes, name


def test_knowledge_fts5_exists(engine):
    from sqlalchemy import text

    with engine.begin() as connection:
        connection.execute(
            text("INSERT INTO know_fts(rowid, content) VALUES (1, 'calibration evidence')")
        )
        rows = connection.execute(
            text("SELECT rowid FROM know_fts WHERE know_fts MATCH '\"calibr\"'")
        ).all()
    assert [row[0] for row in rows] == [1]


def test_knowledge_audit_is_append_only(engine):
    import pytest
    from sqlalchemy import text
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO know_audit(event_id,event_type,actor,subject_id,occurred_at,metadata_json) VALUES ('event-1','test','user:local','subject-1','now','{}')"))
    with pytest.raises(Exception, match="append-only"), engine.begin() as connection:
        connection.execute(text("UPDATE know_audit SET event_type='changed' WHERE event_id='event-1'"))
    with pytest.raises(Exception, match="append-only"), engine.begin() as connection:
        connection.execute(text("DELETE FROM know_audit WHERE event_id='event-1'"))

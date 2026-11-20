import json
from pathlib import Path

from alembic.config import Config

from alembic import command
from sparkle.orchestration.event_bus import OutboxRelay
from sparkle.orchestration.store import WorkflowStore


class RecordingPublisher:
    def __init__(self):
        self.events = []

    def publish(self, event_type, payload, *, event_id):
        self.events.append((event_type, payload, event_id))


def migrate_store(store):
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.attributes["database_url"] = f"sqlite:///{store.path}"
    command.upgrade(config, "head")


def test_task_event_is_written_to_outbox_and_relay_acknowledges(tmp_path):
    store = WorkflowStore(str(tmp_path / "events.db"))
    migrate_store(store)
    with store.connect() as connection:
        connection.execute(
            """INSERT INTO agent_workflows
            (workflow_id,idempotency_key,goal,state,result_json,budget_json,created_at,updated_at)
            VALUES('wf','key','goal','QUEUED',NULL,'{}','now','now')"""
        )
        connection.execute(
            """INSERT INTO agent_tasks
            (task_id,workflow_id,parent_task_id,agent_id,objective,input_json,dependencies_json,
             depth,idempotency_key,state,attempt,created_at,updated_at)
            VALUES('task','wf',NULL,'planning','plan','{}','[]',0,'task-key','QUEUED',0,'now','now')"""
        )
        store.event(connection, "task", None, "QUEUED", "created")

    publisher = RecordingPublisher()
    relay = OutboxRelay(store, publisher, owner="test-relay")
    assert relay.publish_batch() == 1
    assert len(publisher.events) == 1
    event_type, payload, event_id = publisher.events[0]
    assert event_type == "workflow.task.state_changed"
    assert event_id
    assert payload["task_id"] == "task"
    assert payload["to_state"] == "QUEUED"
    assert store.claim_outbox_batch("second-relay") == []


def test_outbox_failure_releases_event_for_retry(tmp_path):
    store = WorkflowStore(str(tmp_path / "retry.db"))
    migrate_store(store)
    with store.connect() as connection:
        connection.execute(
            """INSERT INTO sparkle_event_outbox
            (event_id,aggregate_id,event_type,payload_json,occurred_at,attempts)
            VALUES('event','task','test.event',?, 'now',0)""",
            (json.dumps({"ok": True}),),
        )

    class FailingPublisher:
        def publish(self, *_args, **_kwargs):
            raise RuntimeError("temporary outage")

    assert OutboxRelay(store, FailingPublisher(), owner="relay-a").publish_batch() == 0
    assert len(store.claim_outbox_batch("relay-b")) == 1

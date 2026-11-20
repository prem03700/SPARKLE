"""Transactional outbox relay with at-least-once delivery semantics."""

from __future__ import annotations

import json
import logging
from typing import Protocol
from uuid import uuid4

from sparkle.orchestration.store import WorkflowStore

logger = logging.getLogger(__name__)


class EventPublisher(Protocol):
    def publish(self, event_type: str, payload: dict, *, event_id: str) -> None:
        """Publish an event. Consumers must deduplicate by event_id."""


class OutboxRelay:
    def __init__(
        self, store: WorkflowStore, publisher: EventPublisher, *, owner: str | None = None
    ):
        self.store = store
        self.publisher = publisher
        self.owner = owner or f"outbox-{uuid4()}"

    def publish_batch(self, *, limit: int = 100) -> int:
        """Publish one batch; failed sends remain retryable after lease release/expiry."""
        published = 0
        for row in self.store.claim_outbox_batch(self.owner, limit=limit):
            try:
                self.publisher.publish(
                    row["event_type"], json.loads(row["payload_json"]), event_id=row["event_id"]
                )
            except Exception:
                logger.exception(
                    "Outbox event delivery failed", extra={"event_id": row["event_id"]}
                )
                self.store.release_outbox(row["event_id"], self.owner)
                continue
            if self.store.acknowledge_outbox(row["event_id"], self.owner):
                published += 1
        return published

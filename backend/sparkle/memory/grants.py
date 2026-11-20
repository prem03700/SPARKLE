"""User-managed, default-deny memory grants for registered agents.

This module exposes internal authorization primitives only. Agent identity must be supplied by
trusted orchestration code, never by an HTTP request parameter.
"""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sparkle.common.clock import now_iso, parse_iso
from sparkle.common.types import Sensitivity
from sparkle.identity.contracts import ConsentPurpose
from sparkle.identity.service import IdentityNotFound, identity_service
from sparkle.memory.contracts import StrictModel
from sparkle.memory.errors import (
    MemoryForbidden,
    MemoryNotFound,
    MemoryStateError,
    MemoryValidationError,
)
from sparkle.memory.models import (
    AgentGrant,
    MemoryAudit,
    MemoryOutbox,
    MemoryProvenance,
    MemoryRow,
    MemoryVersion,
)
from sparkle.memory.service import MemoryService
from sparkle.memory.types import MemoryCategory, MemoryStatus
from sparkle.orchestration.agents import AgentRegistry

from pydantic import Field


class AgentGrantCreate(StrictModel):
    agent_id: str = Field(min_length=1, max_length=64)
    scope: str = Field(default="personal", min_length=1, max_length=80)
    categories: list[MemoryCategory] = Field(min_length=1, max_length=5)
    max_sensitivity: Sensitivity = Sensitivity.NORMAL
    can_read: bool = False
    can_propose: bool = False
    expires_at: str | None = Field(default=None, max_length=40)


class AgentMemoryProposal(StrictModel):
    content: str = Field(min_length=1, max_length=4000)
    category: MemoryCategory
    sensitivity: Sensitivity
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)


class AgentGrantRead(StrictModel):
    grant_id: str
    agent_id: str
    scope: str
    categories: list[MemoryCategory]
    max_sensitivity: Sensitivity
    can_read: bool
    can_propose: bool
    created_at: str
    expires_at: str | None
    revoked_at: str | None


class AgentMemoryGrantService:
    def __init__(self, registry: AgentRegistry | None = None):
        self.registry = registry or AgentRegistry()
        self.memories = MemoryService()

    @staticmethod
    def _profile(db: Session) -> None:
        try:
            identity_service.get_profile(db)
        except IdentityNotFound as exc:
            raise MemoryForbidden("profile_required") from exc

    @classmethod
    def _consent(cls, db: Session) -> None:
        cls._profile(db)
        status = identity_service.consent_status(db, ConsentPurpose.MEMORY_PERSISTENCE, "local")
        if not status.allowed:
            raise MemoryForbidden("memory_persistence_consent_required")

    @staticmethod
    def _read(row: AgentGrant) -> AgentGrantRead:
        return AgentGrantRead(
            grant_id=row.grant_id,
            agent_id=row.agent_id,
            scope=row.scope,
            categories=[MemoryCategory(x) for x in row.categories.split(",") if x],
            max_sensitivity=Sensitivity(row.max_sensitivity),
            can_read=bool(row.can_read),
            can_propose=bool(row.can_propose),
            created_at=row.created_at,
            expires_at=row.expires_at,
            revoked_at=row.revoked_at,
        )

    @staticmethod
    def _audit(db: Session, row: AgentGrant, action: str) -> None:
        db.add(MemoryAudit(
            at=now_iso(), actor="user:local", action=action, memory_id=None,
            detail_json=json.dumps({"grant_id": row.grant_id, "agent_id": row.agent_id,
                                    "scope": row.scope}, sort_keys=True, separators=(",", ":")),
        ))
        db.add(MemoryOutbox(
            event_id=str(uuid4()), event_type=action, schema_version="1.0",
            aggregate_id=row.grant_id, occurred_at=now_iso(), correlation_id=None,
            actor_id="user:local",
            payload_json=json.dumps({"grant_id": row.grant_id, "agent_id": row.agent_id,
                                     "scope": row.scope}, sort_keys=True, separators=(",", ":")),
        ))

    def create(self, db: Session, payload: AgentGrantCreate) -> AgentGrantRead:
        self._consent(db)
        try:
            self.registry.get(payload.agent_id)
        except ValueError as exc:
            raise MemoryValidationError("unknown_agent_id") from exc
        if not payload.can_read and not payload.can_propose:
            raise MemoryValidationError("grant_must_allow_at_least_one_capability")
        if payload.expires_at:
            try:
                expiry = parse_iso(payload.expires_at)
            except ValueError as exc:
                raise MemoryValidationError("expires_at_must_be_timezone_aware_iso8601") from exc
            if expiry <= datetime.now(UTC):
                raise MemoryValidationError("grant_expiry_must_be_in_the_future")
            expires_at = expiry.astimezone(UTC).isoformat(timespec="microseconds")
        else:
            expires_at = None

        # Expired grants are closed before inserting a replacement (partial unique index).
        now = now_iso()
        old = db.scalars(select(AgentGrant).where(
            AgentGrant.agent_id == payload.agent_id,
            AgentGrant.scope == payload.scope,
            AgentGrant.revoked_at.is_(None),
        )).all()
        for item in old:
            if item.expires_at is None or item.expires_at > now:
                raise MemoryValidationError("active_grant_already_exists_for_agent_and_scope")
            item.revoked_at = now

        row = AgentGrant(
            grant_id=str(uuid4()), agent_id=payload.agent_id, scope=payload.scope,
            categories=",".join(sorted({x.value for x in payload.categories})),
            max_sensitivity=payload.max_sensitivity.value,
            can_read=int(payload.can_read), can_propose=int(payload.can_propose),
            created_by="user:local", created_at=now, expires_at=expires_at,
        )
        db.add(row)
        try:
            db.flush()
            self._audit(db, row, "memory.agent_grant.created")
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise MemoryValidationError("active_grant_already_exists_for_agent_and_scope") from exc
        db.refresh(row)
        return self._read(row)

    def list(self, db: Session) -> list[AgentGrantRead]:
        self._profile(db)
        rows = db.scalars(select(AgentGrant).order_by(AgentGrant.created_at.desc())).all()
        return [self._read(row) for row in rows]

    def revoke(self, db: Session, grant_id: str) -> None:
        self._profile(db)
        row = db.get(AgentGrant, grant_id)
        if row is None:
            raise MemoryNotFound("agent_grant_not_found")
        if row.revoked_at is None:
            row.revoked_at = now_iso()
            self._audit(db, row, "memory.agent_grant.revoked")
            db.commit()

    def _authorized_grant(self, db: Session, agent_id: str, scope: str, *, action: str) -> AgentGrant:
        # A registry entry establishes identity existence, not authorization.
        self.registry.get(agent_id)
        self._consent(db)
        now = now_iso()
        row = db.scalar(select(AgentGrant).where(
            AgentGrant.agent_id == agent_id, AgentGrant.scope == scope,
            AgentGrant.revoked_at.is_(None),
            (AgentGrant.expires_at.is_(None) | (AgentGrant.expires_at > now)),
        ))
        if row is None or not bool(getattr(row, f"can_{action}")):
            raise MemoryForbidden("agent_memory_grant_missing_or_insufficient")
        return row

    def read(self, db: Session, *, agent_id: str, scope: str, query: str, limit: int = 20):
        grant = self._authorized_grant(db, agent_id, scope, action="read")
        allowed_categories = sorted({x for x in grant.categories.split(",") if x})
        allowed_sensitivity = sorted(
            Sensitivity.up_to(Sensitivity(grant.max_sensitivity))
        )
        terms = re.findall(r"[\w]+", query.casefold(), flags=re.UNICODE)
        if not terms:
            return []
        fts_query = " AND ".join(f'"{term}"' for term in terms[:12])
        category_params = {f"category_{i}": value for i, value in enumerate(allowed_categories)}
        sensitivity_params = {f"sensitivity_{i}": value for i, value in enumerate(allowed_sensitivity)}
        category_slots = ", ".join(f":{key}" for key in category_params)
        sensitivity_slots = ", ".join(f":{key}" for key in sensitivity_params)
        rows = db.execute(
            text(
                f"""
                SELECT m.memory_id
                FROM mem_fts
                JOIN mem_memories AS m ON m.mem_pk = mem_fts.rowid
                WHERE mem_fts MATCH :query
                  AND m.created_by = 'user:local'
                  AND m.scope = :scope
                  AND m.status = 'active'
                  AND (m.expires_at IS NULL OR m.expires_at > :now)
                  AND m.category IN ({category_slots})
                  AND m.sensitivity IN ({sensitivity_slots})
                ORDER BY bm25(mem_fts)
                LIMIT :limit
                """
            ),
            {
                "query": fts_query,
                "scope": scope,
                "now": now_iso(),
                "limit": min(max(limit, 1), 20),
                **category_params,
                **sensitivity_params,
            },
        ).all()
        memories = []
        for (memory_id,) in rows:
            row = db.scalar(select(MemoryRow).where(
                MemoryRow.memory_id == memory_id,
                MemoryRow.created_by == "user:local",
            ))
            if row is None:
                continue
            memories.append(self.memories._read(db, row))
            db.add(MemoryAudit(
                at=now_iso(),
                actor=f"agent:{agent_id}",
                action="memory.agent_read",
                memory_id=memory_id,
                detail_json=json.dumps(
                    {"grant_id": grant.grant_id, "scope": scope},
                    sort_keys=True,
                    separators=(",", ":"),
                ),
            ))
        if memories:
            db.commit()
        return memories

    def authorize_agent_proposals(self, db: Session, *, agent_id: str, scope: str) -> AgentGrantRead:
        """Preflight gate before executing an agent allowed to submit proposals."""
        grant = self._authorized_grant(db, agent_id, scope, action="propose")
        return self._read(grant)

    def _propose_one(
        self,
        db: Session,
        *,
        grant: AgentGrant,
        agent_id: str,
        task_id: str,
        scope: str,
        payload: AgentMemoryProposal,
        proposal_index: int,
    ):
        if payload.category.value not in grant.categories.split(","):
            raise MemoryForbidden("agent_memory_category_not_granted")
        if payload.sensitivity.value not in Sensitivity.up_to(Sensitivity(grant.max_sensitivity)):
            raise MemoryForbidden("agent_memory_sensitivity_not_granted")
        content = payload.content.strip()
        if not content or "\x00" in content:
            raise MemoryValidationError("agent_memory_proposal_content_invalid")
        memory_id = str(uuid5(NAMESPACE_URL, f"sparkle-agent-memory:{task_id}:{proposal_index}"))
        digest = self.memories._content_hash(content)
        existing = db.scalar(select(MemoryRow).where(MemoryRow.memory_id == memory_id))
        if existing is not None:
            version = db.scalar(select(MemoryVersion).where(
                MemoryVersion.memory_id == memory_id,
                MemoryVersion.version_no == existing.current_version,
            ))
            provenance = db.scalar(select(MemoryProvenance).where(
                MemoryProvenance.memory_id == memory_id,
                MemoryProvenance.version_no == existing.current_version,
            ))
            if (
                existing.created_by != "user:local"
                or existing.scope != scope
                or existing.category != payload.category.value
                or existing.sensitivity != payload.sensitivity.value
                or version is None
                or version.content_hash != digest
                or version.confidence != payload.confidence
                or provenance is None
                or provenance.source_ref != task_id
                or provenance.actor != f"agent:{agent_id}"
            ):
                raise MemoryStateError("agent_proposal_idempotency_conflict")
            return self.memories._read(db, existing)

        stamp = now_iso()
        actor = f"agent:{agent_id}"
        row = MemoryRow(
            memory_id=memory_id,
            category=payload.category.value,
            slot=None,
            scope=scope,
            status=MemoryStatus.PROPOSED.value,
            sensitivity=payload.sensitivity.value,
            confidence=payload.confidence,
            pinned=0,
            current_version=1,
            match_hash=digest,
            evidence_count=1,
            created_by="user:local",
            created_at=stamp,
            updated_at=stamp,
        )
        db.add(row)
        db.flush()
        db.add(MemoryVersion(
            version_id=str(uuid4()),
            memory_id=memory_id,
            version_no=1,
            content=content,
            content_hash=digest,
            confidence=payload.confidence,
            change_kind="create",
            change_reason="agent_proposal_requires_user_review",
            created_by=actor,
            created_at=stamp,
        ))
        db.add(MemoryProvenance(
            provenance_id=str(uuid4()),
            memory_id=memory_id,
            version_no=1,
            source_type="agent",
            source_ref=task_id,
            excerpt=content[:400],
            actor=actor,
            kind="origin",
            captured_at=stamp,
        ))
        db.add(MemoryAudit(
            at=stamp,
            actor=actor,
            action="memory.agent_proposed",
            memory_id=memory_id,
            detail_json=json.dumps(
                {"grant_id": grant.grant_id, "task_id": task_id,
                 "category": row.category, "sensitivity": row.sensitivity},
                sort_keys=True,
                separators=(",", ":"),
            ),
        ))
        db.add(MemoryOutbox(
            event_id=str(uuid4()),
            event_type="memory.agent_proposed",
            schema_version="1.0",
            aggregate_id=memory_id,
            occurred_at=stamp,
            correlation_id=None,
            actor_id=actor,
            payload_json=json.dumps(
                {"memory_id": memory_id, "task_id": task_id},
                sort_keys=True,
                separators=(",", ":"),
            ),
        ))
        db.flush()
        return self.memories._read(db, row)

    def propose_many(
        self,
        db: Session,
        *,
        agent_id: str,
        task_id: str,
        scope: str,
        proposals: list[AgentMemoryProposal],
        start_index: int = 0,
    ):
        """Persist a bounded batch atomically; every item remains proposed for user review."""
        if len(proposals) > 5:
            raise MemoryValidationError("agent_memory_proposal_batch_too_large")
        grant = self._authorized_grant(db, agent_id, scope, action="propose")
        try:
            memories = [
                self._propose_one(
                    db,
                    grant=grant,
                    agent_id=agent_id,
                    task_id=task_id,
                    scope=scope,
                    payload=payload,
                    proposal_index=index,
                )
                for index, payload in enumerate(proposals, start=start_index)
            ]
            db.commit()
            return memories
        except Exception:
            db.rollback()
            raise

    def propose(
        self,
        db: Session,
        *,
        agent_id: str,
        task_id: str,
        scope: str,
        payload: AgentMemoryProposal,
        proposal_index: int,
    ):
        """Persist one agent-originated proposal idempotently; it is never activated."""
        return self.propose_many(
            db,
            agent_id=agent_id,
            task_id=task_id,
            scope=scope,
            proposals=[payload],
            start_index=proposal_index,
        )[0]

    def authorize_proposal(self, db: Session, *, agent_id: str, scope: str,
                           category: MemoryCategory, sensitivity: Sensitivity) -> AgentGrantRead:
        """Validate a proposed memory against the active grant; never approves it."""
        grant = self._authorized_grant(db, agent_id, scope, action="propose")
        if category.value not in grant.categories.split(","):
            raise MemoryForbidden("agent_memory_category_not_granted")
        if sensitivity.value not in Sensitivity.up_to(Sensitivity(grant.max_sensitivity)):
            raise MemoryForbidden("agent_memory_sensitivity_not_granted")
        return self._read(grant)


agent_memory_grants = AgentMemoryGrantService()

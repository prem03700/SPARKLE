"""Enumerations for the Memory Engine. Plain values only, shared by models, migrations and
contracts so the three can never disagree about what a legal value is."""

from __future__ import annotations

from enum import StrEnum


class MemoryCategory(StrEnum):
    IDENTITY = "identity"  # who the user is: name, location, employer
    SEMANTIC = "semantic"  # stable facts and preferences
    EPISODIC = "episodic"  # things that happened, with a time
    PROCEDURAL = "procedural"  # how the user wants things done
    PROSPECTIVE = "prospective"  # things to remember to do later


class MemoryStatus(StrEnum):
    PROPOSED = "proposed"  # awaiting user review; never visible to agents
    ACTIVE = "active"  # approved; retrievable within grants
    SUPERSEDED = "superseded"  # replaced by a newer approved memory; history only
    REJECTED = "rejected"  # user declined it
    EXPIRED = "expired"  # retention policy ended it; awaiting purge
    COMPLETED = "completed"  # prospective memory that was done
    DELETED = "deleted"  # purged tombstone: content is gone


class SourceType(StrEnum):
    USER_STATEMENT = "user_statement"
    CONVERSATION = "conversation"
    DOCUMENT = "document"
    AGENT = "agent"
    IMPORT = "import"
    SYSTEM = "system"


class ConflictKind(StrEnum):
    CONTRADICTION = "contradiction"
    DUPLICATE = "duplicate"


class ConflictStatus(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


class ConflictResolution(StrEnum):
    KEEP_EXISTING = "keep_existing"
    KEEP_NEW = "keep_new"
    KEEP_BOTH = "keep_both"
    MEMORY_DELETED = "memory_deleted"  # system-assigned when a party was purged


def values(enum_cls: type[StrEnum]) -> tuple[str, ...]:
    return tuple(member.value for member in enum_cls)


# Statuses in which a memory still participates in duplicate/contradiction detection.
LIVE_STATUSES = (MemoryStatus.ACTIVE.value, MemoryStatus.PROPOSED.value)

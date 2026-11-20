"""Actor identity and sensitivity levels shared by Memory and Knowledge.

Authorization model (see ADR-0007): USER may do everything. SYSTEM may run maintenance but
may not approve memories. AGENT is default-deny and acts only through explicit, expiring,
revocable grants. An Actor is a plain value: constructing one proves nothing. Trust comes from
*who builds it* (the composition root / API layer), never from request payloads.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

_ID = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")


class ActorKind(StrEnum):
    USER = "user"
    SYSTEM = "system"
    AGENT = "agent"


@dataclass(frozen=True)
class Actor:
    kind: ActorKind
    id: str

    def __post_init__(self) -> None:
        if not _ID.match(self.id):
            raise ValueError("actor id must match [A-Za-z0-9_.-]{1,64}")

    @classmethod
    def user(cls, user_id: str = "local") -> Actor:
        return cls(ActorKind.USER, user_id)

    @classmethod
    def system(cls, name: str = "system") -> Actor:
        return cls(ActorKind.SYSTEM, name)

    @classmethod
    def agent(cls, agent_id: str) -> Actor:
        return cls(ActorKind.AGENT, agent_id)

    @property
    def key(self) -> str:
        return f"{self.kind.value}:{self.id}"

    @property
    def is_user(self) -> bool:
        return self.kind is ActorKind.USER

    @property
    def is_agent(self) -> bool:
        return self.kind is ActorKind.AGENT


class Sensitivity(StrEnum):
    NORMAL = "normal"
    PERSONAL = "personal"
    SENSITIVE = "sensitive"
    RESTRICTED = "restricted"

    @property
    def rank(self) -> int:
        return SENSITIVITY_ORDER.index(self)

    @classmethod
    def up_to(cls, maximum: Sensitivity) -> tuple[str, ...]:
        """Values permitted when the ceiling is `maximum` (inclusive)."""
        return tuple(s.value for s in SENSITIVITY_ORDER[: maximum.rank + 1])

    def at_least(self, other: Sensitivity) -> Sensitivity:
        return self if self.rank >= other.rank else other


SENSITIVITY_ORDER: tuple[Sensitivity, ...] = (
    Sensitivity.NORMAL,
    Sensitivity.PERSONAL,
    Sensitivity.SENSITIVE,
    Sensitivity.RESTRICTED,
)

"""Secret redaction for logs and error messages. Best-effort pattern scrub, not a guarantee:
the primary control is never logging prompts, completions, headers or request bodies."""

from __future__ import annotations

import re

_PATTERNS = [
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-~+/=]{8,}"),
    re.compile(r"(?i)((?:api[_-]?key|token|secret|password|authorization)\s*[=:]\s*)\S+"),
    re.compile(r"\b(sk|pk|ghp|gho|xox[abp])[-_][A-Za-z0-9_\-]{12,}"),
    re.compile(r"\b[A-Fa-f0-9]{40,}\b"),
]


def redact(text: str, limit: int = 300) -> str:
    out = text
    out = _PATTERNS[0].sub(r"\1[REDACTED]", out)
    out = _PATTERNS[1].sub(r"\1[REDACTED]", out)
    out = _PATTERNS[2].sub("[REDACTED]", out)
    out = _PATTERNS[3].sub("[REDACTED]", out)
    return out if len(out) <= limit else out[:limit] + "…"

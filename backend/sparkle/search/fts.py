"""Text analysis and FTS5 query construction.

User and document text must never reach FTS5 as raw query syntax: operators (NEAR, AND, "*",
column filters like `text:`) can change meaning or raise errors. We extract word tokens and emit
only quoted terms joined with OR, which FTS5 treats as literals.
"""

from __future__ import annotations

import re

_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)

STOPWORDS = frozenset(
    """a an and are as at be but by for from had has have he her his how i if in into is it its
    me my no not of on or our she so than that the their them then there these they this to
    too us was we were what when where which who why will with you your""".split()
)

_MAX_TOKEN_LEN = 64


def tokenize(text: str) -> list[str]:
    """Lower-cased word tokens (letters/digits in any script; no underscores)."""
    return [t for t in _TOKEN.findall(text.lower()) if len(t) <= _MAX_TOKEN_LEN]


def content_tokens(text: str) -> list[str]:
    """Tokens with stopwords removed; falls back to all tokens if everything is a stopword."""
    tokens = tokenize(text)
    kept = [t for t in tokens if t not in STOPWORDS]
    return kept or tokens


def light_stem(token: str) -> str:
    """Deliberately simple suffix stripper for evidence scoring (FTS uses porter itself).
    Heuristic: it conflates common inflections and will occasionally over- or under-stem."""
    if len(token) <= 3:
        return token
    if token.endswith("ies") and len(token) > 4:
        return token[:-3] + "y"
    for suffix in ("ing", "ed"):
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            stem = token[: -len(suffix)]
            if len(stem) >= 2 and stem[-1] == stem[-2] and stem[-1] not in "lsz":
                stem = stem[:-1]  # running -> run, stopped -> stop
            return stem
    if token.endswith(("sses", "xes", "zes", "ches", "shes")):
        return token[:-2]
    if token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def build_match_query(text: str, *, max_terms: int = 24) -> str | None:
    """FTS5 MATCH expression OR-ing quoted content tokens; None if nothing searchable."""
    seen: dict[str, None] = {}
    for token in content_tokens(text):
        seen.setdefault(token, None)
        if len(seen) >= max_terms:
            break
    if not seen:
        return None
    return " OR ".join(f'"{token}"' for token in seen)

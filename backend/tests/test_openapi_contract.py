"""Guard the public API schema against accidental, unreviewed drift."""

from __future__ import annotations

import json
from pathlib import Path

from sparkle.main import app


SNAPSHOT = Path(__file__).resolve().parents[2] / "contracts" / "openapi.v1.json"


def test_openapi_matches_reviewed_snapshot() -> None:
    expected = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert app.openapi() == expected

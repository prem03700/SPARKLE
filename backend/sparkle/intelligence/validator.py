"""Response Validator: model output is untrusted until it parses AND satisfies a schema.

Strict by design: no regex "find the JSON somewhere" extraction (ambiguous and injectable);
only a single optional markdown fence is stripped. Validation errors are described by schema
path + failed keyword only, never by echoing model content.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

MAX_OUTPUT_BYTES = 1_048_576
_FENCE = re.compile(r"^```(?:json)?\s*\n(.*)\n```$", re.DOTALL)


class InvalidSchemaError(ValueError):
    pass


@dataclass(frozen=True)
class ValidationOutcome:
    ok: bool
    data: Any = None
    errors: list[str] = field(default_factory=list)


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-finite number {name}")


def check_schema(schema: dict[str, Any]) -> None:
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise InvalidSchemaError(f"invalid JSON Schema: {exc.message[:120]}") from exc
    if '"$ref"' in json.dumps(schema) and any(
        isinstance(v, str) and v.startswith(("http://", "https://", "file:"))
        for v in _iter_refs(schema)
    ):
        raise InvalidSchemaError("remote $ref is not allowed")


def _iter_refs(node: Any):
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "$ref":
                yield v
            else:
                yield from _iter_refs(v)
    elif isinstance(node, list):
        for v in node:
            yield from _iter_refs(v)


class ResponseValidator:
    def validate(
        self, text: str, schema: dict[str, Any] | None, max_bytes: int = MAX_OUTPUT_BYTES
    ) -> ValidationOutcome:
        if len(text.encode("utf-8", "ignore")) > max_bytes:
            return ValidationOutcome(False, errors=["output exceeds size limit"])
        if schema is None:
            return ValidationOutcome(True, data=None)
        body = text.strip()
        fenced = _FENCE.match(body)
        if fenced:
            body = fenced.group(1).strip()
        try:
            data = json.loads(body, parse_constant=_reject_constant)
        except (ValueError, RecursionError):
            return ValidationOutcome(False, errors=["output is not valid JSON"])
        validator = Draft202012Validator(schema)
        errors = sorted(validator.iter_errors(data), key=lambda e: list(map(str, e.path)))
        if errors:
            described = [
                "at $" + "".join(f"[{p!r}]" for p in e.path) + f": failed '{e.validator}'"
                for e in errors[:5]
            ]
            return ValidationOutcome(False, errors=described)
        return ValidationOutcome(True, data=data)

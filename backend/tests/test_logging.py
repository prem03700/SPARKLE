from __future__ import annotations

import json
import logging

from sparkle.core.logging import JsonFormatter


def test_json_formatter_emits_safe_structured_request_fields() -> None:
    record = logging.LogRecord(
        name="sparkle.request", level=logging.INFO, pathname="api.py", lineno=1,
        msg="request_complete", args=(), exc_info=None,
    )
    record.request_id = "request-123"
    record.method = "GET"
    record.path = "/api/v1/health"
    record.status_code = 200
    record.authorization = "must-not-be-serialized"

    output = json.loads(JsonFormatter().format(record))
    assert output["message"] == "request_complete"
    assert output["request_id"] == "request-123"
    assert output["method"] == "GET" and output["status_code"] == 200
    assert "authorization" not in output

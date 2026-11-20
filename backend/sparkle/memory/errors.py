"""Memory Engine errors. They subclass the platform's SparkleError so the API layer's existing
handler renders them in the standard error envelope."""

from __future__ import annotations

from sparkle.core.errors import SparkleError


class MemoryForbidden(SparkleError):
    def __init__(self, message: str = "not permitted", code: str = "memory_forbidden") -> None:
        super().__init__(code, message, 403)


class MemoryNotFound(SparkleError):
    def __init__(self, message: str = "memory not found") -> None:
        super().__init__("memory_not_found", message, 404)


class MemoryStateError(SparkleError):
    def __init__(self, message: str, code: str = "memory_invalid_state") -> None:
        super().__init__(code, message, 409)


class MemoryValidationError(SparkleError):
    def __init__(self, message: str, code: str = "memory_invalid") -> None:
        super().__init__(code, message, 422)


class MemoryRateLimited(SparkleError):
    def __init__(self, message: str = "too many proposals; try again later") -> None:
        super().__init__("memory_rate_limited", message, 429)

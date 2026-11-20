"""Inference Manager: routing -> context fit -> bounded retry/timeout -> validation.

Safety properties (each covered by tests):
- One overall deadline per request; per-attempt timeouts derive from the remaining budget.
- Retries only for provider-health errors, exponential backoff with jitter.
- Failover only along the router's explicit chain; never to an unlisted/remote provider.
- Embeddings never fail over (a different model means a different vector space).
- Logs carry ids/codes/latency only: no prompts, completions, headers or exception text.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sparkle.intelligence.context import (
    ContextManager,
    ContextOverflowError,
    ContextPolicy,
)
from sparkle.intelligence.contracts import (
    CHAT_CATEGORIES,
    Attempt,
    EmbeddingRequest,
    EmbeddingResult,
    ErrorCode,
    ErrorInfo,
    InferenceRequest,
    InferenceResult,
    Message,
    ModelCategory,
    ResultStatus,
    Role,
    Usage,
)
from sparkle.intelligence.health import CircuitState, ModelHealthMonitor
from sparkle.intelligence.providers.base import (
    FAILOVER_CODES,
    RETRYABLE_CODES,
    ChatParams,
    InferenceProvider,
    ProviderError,
)
from sparkle.intelligence.redaction import redact
from sparkle.intelligence.registry import ModelProfile, ModelRegistry
from sparkle.intelligence.router import ModelRouter, RouteQuery
from sparkle.intelligence.validator import InvalidSchemaError, ResponseValidator, check_schema

log = logging.getLogger("sparkle.intelligence")

_REQUEST_LEVEL = {
    ErrorCode.INVALID_REQUEST,
    ErrorCode.NO_MODEL_AVAILABLE,
    ErrorCode.POLICY_DENIED,
    ErrorCode.UNSUPPORTED_CAPABILITY,
}


@dataclass(frozen=True)
class InferencePolicy:
    default_timeout_seconds: float = 120.0
    max_retries: int = 2
    backoff_base_seconds: float = 0.5
    backoff_max_seconds: float = 8.0
    repair_attempts: int = 1
    context_policy: ContextPolicy = ContextPolicy.ERROR


def _status_for(code: ErrorCode, retryable: bool) -> ResultStatus:
    if code in _REQUEST_LEVEL:
        return ResultStatus.REJECTED
    return ResultStatus.RETRYABLE_FAILURE if retryable else ResultStatus.PERMANENT_FAILURE


class InferenceManager:
    def __init__(
        self,
        providers: dict[str, InferenceProvider],
        registry: ModelRegistry,
        router: ModelRouter,
        health: ModelHealthMonitor,
        *,
        context: ContextManager | None = None,
        validator: ResponseValidator | None = None,
        policy: InferencePolicy | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        jitter: Callable[[], float] = random.random,
    ) -> None:
        self._providers = providers
        self._registry = registry
        self._router = router
        self._health = health
        self._context = context or ContextManager()
        self._validator = validator or ResponseValidator()
        self._policy = policy or InferencePolicy()
        self._sleep = sleep
        self._clock = clock
        self._jitter = jitter

    # ------------------------------------------------------------------ shared machinery
    async def _call(
        self,
        profile: ModelProfile,
        deadline: float,
        attempts: list[Attempt],
        make_call: Callable[[InferenceProvider, float], Awaitable[Any]],
    ) -> tuple[Any, ErrorInfo | None]:
        provider = self._providers[profile.provider]
        if not self._health.allow(profile.id):
            attempts.append(
                Attempt(
                    model_id=profile.id,
                    provider=profile.provider,
                    outcome="skipped",
                    error_code=ErrorCode.CIRCUIT_OPEN,
                )
            )
            return None, ErrorInfo(
                code=ErrorCode.CIRCUIT_OPEN,
                message=f"circuit open for {profile.id}",
                retryable=True,
            )
        tries = 0
        while True:
            remaining = deadline - self._clock()
            if remaining <= 0:
                self._health.release_probe(profile.id)
                return None, ErrorInfo(
                    code=ErrorCode.TIMEOUT, message="request deadline exceeded", retryable=True
                )
            start = self._clock()
            try:
                async with asyncio.timeout(remaining):
                    resp = await make_call(provider, remaining)
            except ProviderError as exc:
                code, msg = exc.code, exc.message
            except TimeoutError:
                code, msg = ErrorCode.TIMEOUT, "attempt timed out"
            except Exception as exc:  # noqa: BLE001 - adapters must not leak; never echo str(exc)
                code, msg = ErrorCode.PROVIDER_ERROR, f"unexpected {type(exc).__name__}"
            else:
                ms = (self._clock() - start) * 1000
                self._health.record_success(profile.id, ms)
                attempts.append(
                    Attempt(
                        model_id=profile.id,
                        provider=profile.provider,
                        outcome="ok",
                        latency_ms=round(ms, 2),
                    )
                )
                return resp, None
            ms = (self._clock() - start) * 1000
            attempts.append(
                Attempt(
                    model_id=profile.id,
                    provider=profile.provider,
                    outcome="error",
                    error_code=code,
                    latency_ms=round(ms, 2),
                )
            )
            self._health.record_failure(profile.id, code)
            err = ErrorInfo(code=code, message=redact(msg), retryable=code in RETRYABLE_CODES)
            if (
                err.retryable
                and tries < self._policy.max_retries
                and self._health.state(profile.id) is not CircuitState.OPEN
            ):
                delay = min(
                    self._policy.backoff_max_seconds, self._policy.backoff_base_seconds * 2**tries
                ) * (0.5 + self._jitter() / 2)
                await self._sleep(min(delay, max(0.0, deadline - self._clock())))
                tries += 1
                continue
            return None, err

    def _fail(self, request_id: Any, err: ErrorInfo, attempts: list[Attempt], cls: type) -> Any:
        status = _status_for(err.code, err.retryable)
        return cls(request_id=request_id, status=status, error=err, attempts=attempts)

    # ------------------------------------------------------------------------- inference
    async def infer(self, req: InferenceRequest) -> InferenceResult:
        attempts: list[Attempt] = []
        deadline = self._clock() + (req.timeout_seconds or self._policy.default_timeout_seconds)

        def reject(code: ErrorCode, msg: str) -> InferenceResult:
            return self._fail(
                req.request_id, ErrorInfo(code=code, message=msg), attempts, InferenceResult
            )

        if req.category not in CHAT_CATEGORIES:
            code = (
                ErrorCode.INVALID_REQUEST
                if req.category is ModelCategory.EMBEDDINGS
                else ErrorCode.UNSUPPORTED_CAPABILITY
            )
            return reject(code, f"category '{req.category.value}' is not served by infer()")
        if req.output_schema is not None:
            try:
                check_schema(req.output_schema)
            except InvalidSchemaError as exc:
                return reject(ErrorCode.INVALID_REQUEST, str(exc))

        has_images = any(m.images for m in req.messages)
        decision = self._router.route(
            RouteQuery(
                category=req.category,
                model_id=req.model_id,
                needs_vision=has_images or req.category is ModelCategory.VISION,
                needs_structured=req.output_schema is not None,
                allow_remote=req.allow_remote,
            )
        )
        if not decision.candidates:
            why = ", ".join(f"{k}: {v}" for k, v in decision.rejected.items()) or "none registered"
            return reject(decision.error_code, f"no eligible model ({why})")

        last_err: ErrorInfo | None = None
        for profile in decision.candidates:
            if self._clock() >= deadline:
                break
            result, last_err = await self._try_profile(req, profile, deadline, attempts)
            if result is not None:
                return result
            assert last_err is not None
            if last_err.code not in FAILOVER_CODES | {
                ErrorCode.CIRCUIT_OPEN,
                ErrorCode.CONTEXT_OVERFLOW,
            }:
                break
        err = last_err or ErrorInfo(
            code=ErrorCode.TIMEOUT, message="request deadline exceeded", retryable=True
        )
        log.warning(
            "inference failed request=%s code=%s attempts=%d",
            req.request_id,
            err.code.value,
            len(attempts),
        )
        return self._fail(req.request_id, err, attempts, InferenceResult)

    async def _try_profile(
        self,
        req: InferenceRequest,
        profile: ModelProfile,
        deadline: float,
        attempts: list[Attempt],
    ) -> tuple[InferenceResult | None, ErrorInfo | None]:
        reserved = min(
            req.max_output_tokens or profile.max_output_tokens, profile.max_output_tokens
        )
        try:
            msgs, ctx = self._context.fit(
                req.messages,
                self._registry.effective_context(profile.id),
                reserved,
                self._policy.context_policy,
            )
        except ContextOverflowError as exc:
            attempts.append(
                Attempt(
                    model_id=profile.id,
                    provider=profile.provider,
                    outcome="skipped",
                    error_code=ErrorCode.CONTEXT_OVERFLOW,
                )
            )
            return None, ErrorInfo(code=ErrorCode.CONTEXT_OVERFLOW, message=str(exc))

        send = msgs
        repairs_left = self._policy.repair_attempts if req.output_schema is not None else 0
        while True:
            params = {
                "model": profile.provider_model,
                "messages": send,
                "json_schema": req.output_schema,
                "temperature": req.temperature
                if req.temperature is not None
                else profile.temperature,
                "max_output_tokens": reserved,
                "context_window": self._registry.effective_context(profile.id),
                "think": profile.think,
                "keep_alive": profile.keep_alive,
            }
            resp, err = await self._call(
                profile,
                deadline,
                attempts,
                lambda prov, remaining, p=params: prov.chat(ChatParams(timeout=remaining, **p)),
            )
            if err is not None:
                return None, err

            truncated = resp.finish_reason == "length"
            outcome = self._validator.validate(resp.text, req.output_schema)
            if outcome.ok and resp.text.strip():
                log.info(
                    "inference ok request=%s model=%s attempts=%d",
                    req.request_id,
                    profile.id,
                    len(attempts),
                )
                return (
                    InferenceResult(
                        request_id=req.request_id,
                        status=ResultStatus.SUCCESS,
                        model_id=profile.id,
                        provider=profile.provider,
                        text=resp.text,
                        data=outcome.data,
                        validated=req.output_schema is not None,
                        truncated=truncated,
                        usage=Usage(
                            prompt_tokens=resp.prompt_tokens,
                            completion_tokens=resp.completion_tokens,
                            total_ms=resp.total_ms,
                            load_ms=resp.load_ms,
                            eval_ms=resp.eval_ms,
                        ),
                        context=ctx,
                        attempts=attempts,
                    ),
                    None,
                )
            problems = outcome.errors or ["empty or truncated output"]
            if truncated or repairs_left <= 0:
                note = "output truncated at max_output_tokens" if truncated else "; ".join(problems)
                return (
                    InferenceResult(
                        request_id=req.request_id,
                        status=ResultStatus.PERMANENT_FAILURE,
                        model_id=profile.id,
                        provider=profile.provider,
                        context=ctx,
                        attempts=attempts,
                        error=ErrorInfo(code=ErrorCode.VALIDATION_FAILED, message=note),
                    ),
                    None,
                )
            repairs_left -= 1
            send = [
                *msgs,
                Message(
                    role=Role.USER,
                    content=(
                        "Your previous reply failed validation ("
                        + "; ".join(problems)
                        + "). Reply again with ONLY JSON that satisfies the required schema."
                    ),
                ),
            ]

    # ------------------------------------------------------------------------ embeddings
    async def embed(self, req: EmbeddingRequest) -> EmbeddingResult:
        attempts: list[Attempt] = []
        deadline = self._clock() + (req.timeout_seconds or self._policy.default_timeout_seconds)
        decision = self._router.route(
            RouteQuery(
                category=ModelCategory.EMBEDDINGS,
                model_id=req.model_id,
                allow_remote=req.allow_remote,
            )
        )
        if not decision.candidates:
            why = ", ".join(f"{k}: {v}" for k, v in decision.rejected.items()) or "none registered"
            err = ErrorInfo(code=decision.error_code, message=f"no eligible model ({why})")
            return self._fail(req.request_id, err, attempts, EmbeddingResult)
        profile = decision.candidates[0]  # no failover: vector spaces are model-specific
        resp, err = await self._call(
            profile,
            deadline,
            attempts,
            lambda prov, remaining: prov.embed(profile.provider_model, req.texts, remaining),
        )
        if err is not None:
            return self._fail(req.request_id, err, attempts, EmbeddingResult)
        dims = len(resp.vectors[0])
        if profile.embedding_dimensions and dims != profile.embedding_dimensions:
            e = ErrorInfo(
                code=ErrorCode.VALIDATION_FAILED,
                message=f"embedding dimension {dims} != expected {profile.embedding_dimensions}",
            )
            return self._fail(req.request_id, e, attempts, EmbeddingResult)
        return EmbeddingResult(
            request_id=req.request_id,
            status=ResultStatus.SUCCESS,
            model_id=profile.id,
            provider=profile.provider,
            vectors=resp.vectors,
            dimensions=dims,
            attempts=attempts,
        )

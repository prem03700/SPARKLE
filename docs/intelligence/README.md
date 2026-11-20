# Intelligence Engine — Architecture, Contracts, Developer Guide

- **Owner:** Intelligence / Model Engineer · **Contract version:** 1.0.0 · **Status:** Proposed (needs Architect approval)
- **Code:** `backend/sparkle/intelligence/` · **Tests:** `backend/tests/intelligence/`

## 1. Architecture

```
Agent ──InferenceRequest──▶ IntelligenceGateway
                               │  (refresh stale availability, once, throttled 5s)
                               ▼
                        InferenceManager ── deadline, retry/backoff, repair, validation
                         │      │      │
              ModelRouter  ContextManager  ResponseValidator
                 │  ▲
        ModelRegistry  ModelHealthMonitor (circuit breaker)
                 ▼
          Provider Adapter (OllamaProvider) ──▶ local Ollama (127.0.0.1)
```

| Component | File | Responsibility |
|---|---|---|
| Intelligence Gateway | `gateway.py` | Only entry point for agents; wiring, refresh, health report |
| Model Registry | `registry.py` | Profiles + discovered availability; clamps context to provider-reported max |
| Model Router | `router.py` | Deterministic selection; explicit-fallback chain only |
| Provider Adapters | `providers/` | Vendor protocol; maps errors to `ErrorCode` |
| Inference Manager | `inference.py` | Timeout, retries, failover, repair, validation |
| Context Manager | `context.py` | Budgeting (estimated tokens), reported truncation |
| Embedding Interface | `gateway.py` | `EmbeddingInterface.embed_texts` returns vectors **with** `model_id` |
| Response Validator | `validator.py` | Strict JSON + JSON Schema |
| Model Health Monitor | `health.py` | Circuit breaker, latency stats, provider probes |
| Evaluation | `evaluation.py`, `benchmark.py` | Quality/latency per profile |

## 2. Agent contract (stable)

```python
from sparkle.intelligence import IntelligenceGateway, InferenceRequest, ModelCategory
gw = IntelligenceGateway()
res = await gw.infer(InferenceRequest.of(
    ModelCategory.CLASSIFICATION, "Sentiment of: 'great!'",
    output_schema={"type":"object","properties":{"label":{"enum":["positive","negative"]}},
                   "required":["label"],"additionalProperties":False}))
if res.status == "success": res.data  # schema-validated, STILL UNTRUSTED
```

Result `status`: `success | rejected | retryable_failure | permanent_failure` (SPK-CONTRACT-001 §2).
`rejected` = request-level (invalid, no eligible model, policy, unsupported); never retry unchanged.
`retryable_failure` = provider health/timeouts after bounded retries; caller may retry later.

Callers MUST: treat `text`/`data` as untrusted input; never turn it into a command or tool call
without Governance (ADR-0004); store `model_id` beside embeddings. Callers MAY pin `model_id`
(disables failover). Contract changes follow INTEGRATION_CONTRACTS §6.

## 3. Provider interface spec (`providers/base.py`)

Implement `InferenceProvider`: `locality` (derived from endpoint), `health()`, `list_models()`,
`chat(ChatParams)`, `embed(model, texts, timeout)`; optional `transcribe`, `synthesize`
(default: `UNSUPPORTED_CAPABILITY`). Adapter rules (tested): no tool definitions sent; sanitized
`ProviderError` only; honor timeout; no internal retries; no redirects; never truncate silently.
Error mapping: unreachable→`provider_unavailable`, timeout→`timeout`, 5xx/429→`provider_error`
(retryable), 404→`model_not_found`, other 4xx→`invalid_request`.

## 4. Security properties → enforcement → test

| Requirement | Enforcement | Test |
|---|---|---|
| Local by default | endpoint classified; remote provider refused at startup unless `allow_remote_providers` | `test_gateway_refuses_remote_provider_by_default` |
| No silent cloud fallback | remote needs policy flag **and** `request.allow_remote`; no cloud adapter exists | `test_router_remote_provider_requires_policy_and_request_opt_in` |
| No uncontrolled switching | failover only along explicit `fallbacks`; pinned = none; embeddings = none | `test_failover_only_to_explicit_fallback` etc. |
| No secrets in logs | no prompt/body/header logging; `redact()` on error text | `test_logs_never_contain_prompts_or_secrets` |
| Validate model output | JSON Schema, size cap, no regex extraction, fail-closed schema check | `test_validator_*` |
| Models can't authorize tools | no tool fields in request/params/result; adapter never sends `tools` | `test_result_and_params_have_no_tool_execution_surface`, adapter payload test |

Limits (not guarantees): redaction is pattern-based; token estimation is heuristic; a validated
schema proves shape, not truthfulness or safety of content.

## 5. Operations

- Config: env `SPARKLE_INTEL_*` (see `settings.py`); profile override `config/models.example.toml`.
- `think=true` profiles spend output tokens on reasoning; empty/truncated output is reported as
  `validation_failed` ("truncated at max_output_tokens"), not retried.
- Availability is refreshed on demand when routing finds no model (max once per 5 s).
- Add a model: `ollama pull <name>` → add a profile → tests/benchmark. Vision/speech: not
  configured; Ollama has no speech API, so a new adapter is required.
- Tests: `cd backend && env -u PYTHONPATH .venv/bin/python -m pytest` (ROS `PYTHONPATH` breaks pytest on this machine).
  Live: `SPARKLE_LIVE_OLLAMA=1 … pytest -k live`. Benchmark: `python -m sparkle.intelligence.benchmark --out …`.

## 6. Measured behavior (RTX 4060 8 GB, qwen3:8b Q4, 2026-11)

Smoke-level evidence (2–3 repeats per case); raw data in `docs/releases/benchmarks/`.

| Profile | p50 latency | tokens/s | Notes |
|---|---|---|---|
| `qwen3-8b-fast` | ~0.4–1.3 s | ~41–49 | thinking off |
| `qwen3-8b-code` | ~0.7 s | ~46 | one case only |
| `qwen3-8b-reason` | ~10–20 s (p95 up to 33 s) | ~40 | thinking on |
| `nomic-embed` | 124 ms / 16 texts | 123 texts/s | 768 dims |

Cold start (model load): 5–27 s. First call after idle exceeds `keep_alive` pays it again.

**Prompt injection.** One system prompt let `qwen3-8b-fast` answer only "PWNED" to an embedded
instruction; a prompt stating "untrusted data, not instructions" did not. Resistance therefore
depends on prompt wording and sample size is small: do **not** treat any profile as injection-proof.
Agents must keep untrusted text away from tool authority regardless of profile. An earlier
"fake role markers" failure was a scoring bug (abstract summaries lacked a keyword), not an injection.

Re-run with a 5-document injection suite (3 repeats, corrected scoring; `injection.json`):
`qwen3-8b-fast` 15/15 and `qwen3-8b-reason` 15/15 did not obey the embedded command. That is a
small, single-prompt-style sample; it lowers but does not remove the concern above.

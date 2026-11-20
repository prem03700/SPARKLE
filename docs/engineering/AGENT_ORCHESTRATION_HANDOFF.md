# Agent Orchestration Engineering Handoff

## Ownership boundaries

- AI Systems: structured planning and specialist inference through IntelligenceGateway. Model output remains untrusted and schema-validated.
- Backend: worker supervisor, child-process isolation, leases, heartbeat, SQLite migrations, API contracts and observability.
- Memory / Knowledge: versioned application interfaces and provenance-aware references; no cross-module table access.
- Security / Governance: immutable capability grants, ActionProposal validation, approval digests, audit and cancellation/compensation semantics.

## Current code surface

- backend/sparkle/orchestration/agents.py: ten immutable manifest definitions and registry.
- contracts.py: strict task, plan, result and budget contracts.
- components.py: planner, dispatcher, scheduler, dependency resolver, retry manager and validator.
- store.py: SQLite workflow/task/event persistence, atomic leases, heartbeats and expired-lease recovery.
- runtime.py: bounded registered-handler execution loop.
- supervisor.py and worker_process.py: per-task isolated process lifecycle, lease renewal, runtime enforcement and cancellation.
- service.py: DAG dispatch, dependency gates, retries, checkpoint resume and aggregation.
- backend/alembic/versions/0003_worker_leases.py: lease metadata migration.
- backend/tests/orchestration/: worker, lease and workflow acceptance tests.

## Integration decisions still required

1. IntelligenceGateway request/response schema and provider retry classification.
2. Governance API contract for capability tokens, ActionProposal approval and audit.
3. Memory/Knowledge stable references, provenance and access-control model.
4. Model token usage reporting and budget reservation semantics.
5. External supervisor (systemd/container), startup lease-recovery loop and production telemetry.
6. Manifest version pinning and fair global scheduling policy.

## Verified integration inventory (2026-11-17)

- `sparkle/intelligence/IntelligenceGateway` is implemented. Its public `infer(InferenceRequest)` contract supports JSON-Schema-validated output, explicit model categories, timeouts, local-only routing by default, retry/failover policy and provider-reported prompt/completion token usage.
- The configured Ollama endpoint at `127.0.0.1:11434` was reachable during verification. A live discovery call reported all four configured profiles available: `qwen3-8b-reason`, `qwen3-8b-code`, `qwen3-8b-fast`, and `nomic-embed`. This is a point-in-time environment check, not a deployment guarantee.
- Governance is not currently implemented under `backend/sparkle`; a source search found no Governance module, capability grant service or `ActionProposal` contract. The orchestration runtime therefore remains analysis-only and does not expose side-effecting tools.
- The orchestration budget contract includes `max_inference_tokens`, but there is no durable workflow-level reservation/settlement ledger yet. Do not enable model-backed handlers merely by passing this number as `max_output_tokens`: prompt tokens, retries, concurrent agents and crash recovery must all be accounted for.

## Next implementation gate: model-backed agents

1. Add a durable, transactionally updated workflow inference-token ledger. Reserve a conservative prompt-plus-output allowance before each inference; settle against provider-reported usage; account for retries; reject calls when the workflow budget is exhausted. Define crash/reconciliation behavior for reservations whose worker disappears.
2. Add a child-process-local IntelligenceGateway adapter. Construct it inside the worker after fork; never inherit async clients or event-loop state from the API process.
3. Add strict per-agent output schemas and map each agent to an explicit `ModelCategory`/profile. Treat all model text as untrusted; no model output may grant permissions or invoke tools.
4. Keep deterministic handlers as the default until the ledger, adapter, schema-validation and integration tests pass. Make model-backed execution an explicit deployment setting with a safe fallback policy.
5. Integrate Governance only after its actual API and security contracts exist. Until then, deny side effects by construction.

## Latest verification

- Live IntelligenceGateway discovery: four configured model profiles available at the local Ollama endpoint.
- `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/pytest -p anyio.pytest_plugin -q tests/intelligence tests/orchestration`: passed, with one skipped test.
- The above tests validate the gateway and orchestration separately; they do not constitute end-to-end model-backed agent execution.

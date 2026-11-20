# SPARKLE Gen 4 Agent Runtime and Orchestration

Status: executable multi-agent workflow with process-isolated task workers, SQLite leases and checkpoint recovery. Model-backed specialists and Governance-authorized side effects remain integration gates.

## Architecture

User -> FastAPI task contract -> OrchestrationService -> AgentRegistry and immutable manifests -> bounded TaskPlanner DAG -> DependencyResolver and TaskScheduler -> TaskDispatcher -> WorkerSupervisor -> isolated child process -> AgentRuntime -> SQLite checkpoint store -> ResultValidator -> aggregate.

The API process schedules work; each task handler runs in a dedicated child process. The supervisor owns the durable lease, renews its heartbeat, enforces wall-clock limits, terminates cancelled or over-budget workers and releases the lease. The child opens a fresh SQLite store rather than inheriting parent connections or locks.

Current handlers are deterministic baseline implementations. Model-backed handlers must call IntelligenceGateway, validate structured output and retain the output's untrusted status.

## Lifecycle

CREATED -> QUEUED -> RUNNING -> SUCCEEDED | FAILED | ABANDONED.
RUNNING -> CANCEL_REQUESTED -> CANCELLED.
WAITING indicates a scheduler is waiting for a live lease or dependency/recovery condition. Expired leases are atomically reclaimed; retries remain bounded by each workflow's retry budget.

## Initial manifests

| Agent | Responsibility | Capabilities |
|---|---|---|
| personal_assistant | intake and synthesis | intake, synthesis |
| research | evidence gathering | research, source_analysis |
| knowledge | knowledge structuring | knowledge, classification |
| learning | learning plans | learning, instruction |
| coding | code analysis | coding, review |
| planning | decomposition | planning, delegation |
| execution | governed execution coordination | execution, validation |
| automation | workflow design | automation, scheduling |
| communication | communication drafts | communication, summarization |
| rnd | technical exploration | experimentation, analysis |

All manifests default to Governance-required, empty tool allowlists and bounded concurrency. Agent code cannot mutate manifests or grant permissions.

## API

- GET /api/v1/agents
- POST /api/v1/workflows — idempotent submission; returns QUEUED workflow
- POST /api/v1/workflows/{id}/run — schedule and supervise the DAG
- GET /api/v1/workflows/{id} — durable status and results
- POST /api/v1/workflows/{id}/cancel — request cancellation and terminate active worker

Submission includes bounded task, runtime, inference-token, retry and delegation-depth budgets. Unknown fields are rejected. Workflow idempotency is keyed by caller-provided idempotency key.

## Worker and recovery semantics

A task can be claimed only by one worker using an atomic SQLite write transaction. A lease includes owner, expiry and heartbeat timestamps. The supervisor renews the lease while the child is alive. A dead worker's expired lease is recovered on the next workflow run; retry exhaustion moves the task to FAILED. Workflow restart skips succeeded tasks and resumes eligible tasks from durable checkpoints.

A task may execute more than once if a worker crashes after performing a side effect but before committing success. Handlers must therefore be idempotent. Exactly-once execution is not claimed. Current handlers are analysis-only and perform no external side effects.

The implementation uses POSIX fork workers and is currently targeted at the Linux local runtime. The worker creates a fresh SQLite connection and lock set after fork. The API's async event loop supervises child processes and does not execute agent handlers itself.

## Governance boundary

This workflow performs analysis only. The Execution Agent emits policy descriptions, not shell commands. Real side effects must become immutable ActionProposals and pass Governance, user approval where required, and the approved adapter. No generic shell tool is registered. Requested capabilities are declarative and do not confer permissions.

## Verification

Orchestration tests cover ten-agent dependency execution, child-process isolation, transient retry, permanent failure, exclusive leases, heartbeat, expired-lease recovery, running-worker cancellation, idempotency and dependency-cycle rejection. Alembic migration 0003 adds lease metadata.

## Remaining integration gates

1. Connect model-backed planning and specialist handlers through IntelligenceGateway; enforce actual inference-token accounting against max_inference_tokens.
2. Integrate Memory and Knowledge repositories through stable references and provenance; do not query their private tables.
3. Integrate Governance capability grants, ActionProposal validation, approval and audit before enabling side effects.
4. Add external process supervision (systemd/container worker service), startup recovery loop and operational metrics.
5. Persist manifest versions and agent-run telemetry; enforce manifest version pinning and fair global scheduling.
6. Replace deterministic ten-agent planning template with model-backed structured plans constrained by budget, capability allowlists and cycle detection.

This is a functioning local orchestration runtime, not yet a production-hardened distributed worker platform.

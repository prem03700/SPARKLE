# ADR-0005: Model-independent Intelligence Gateway with explicit failover

- **Status:** Proposed (Architect approval required)
- **Owner:** Intelligence / Model Engineer

## Decision
All inference goes through `IntelligenceGateway` using versioned contracts. Provider specifics live
only in adapters. Ollama on loopback is the sole provider. Model output is untrusted data.

## Key choices
1. **Profiles, not raw models.** Several workload profiles may share one provider model with different `think`/temperature/context settings.
2. **Explicit failover.** Fallbacks are listed per profile; no implicit "any eligible model". Pinned requests and embeddings never fail over.
3. **Remote needs two opt-ins** (system policy + per-request) and no cloud adapter ships now.
4. **No tool surface** in request, provider params or result; execution authority stays with Governance (ADR-0004).
5. **Structured output = provider hint + our own validation.** The provider's `format` is not trusted.
6. **No HTTP inference endpoint yet** — only read-only model/health endpoints — until API authentication exists.

## Consequences
- Predictable, auditable routing; failover requires deliberate configuration.
- Heuristic token budgeting may mis-estimate by tens of percent; margins are conservative.
- Vision and speech categories are declared but unserved until adapters/models exist.

## Revisit when
A second provider is added, cloud use is requested, or API authentication lands.

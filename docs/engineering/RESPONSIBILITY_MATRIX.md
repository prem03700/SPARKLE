# Responsibility Matrix — Nine Engineering Roles

The nine roles below are accountable workstreams, not a claim that nine human employees are assigned. In the current solo-founder setup, the Founder/Chief Software Architect acts as approver and may temporarily perform multiple roles. Separate agent prompts can support execution, but an AI role is not an independent reviewer or accountable employee.

| Role | Owns | Deliverables | Must coordinate with | Acceptance authority |
|---|---|---|---|---|
| 1. Platform / Core Engineer | app bootstrap, config, logging, DI, API foundation | Core module, dev setup, health, error contract | all roles | Architect |
| 2. Identity & Memory Engineer | profile, consent, memory lifecycle | schemas, repositories, APIs, privacy controls | Governance, Knowledge | Architect + security review |
| 3. Agent Orchestration Engineer | task graph, dispatch, durable state | task model, state machine, lease protocol | Runtime, Core | Architect |
| 4. Agent Runtime Engineer | isolated process, agent protocol, tools | worker, budgets, capability boundary | Orchestration, Intelligence, Governance | Architect + security review |
| 5. Knowledge & Research Engineer | sources, documents, retrieval, provenance | ingestion pipeline, claim/evidence model | Memory, Intelligence | Architect |
| 6. Intelligence / Model Engineer | Ollama adapter, prompts, structured generation, evals | provider interface, output validation, eval suite | Runtime, Knowledge | Architect |
| 7. Execution & Automation Engineer | action adapters, schedules, approvals integration | proposal/action lifecycle, scheduler, audit integration | Governance, Orchestration | Architect + security review |
| 8. Frontend / UX Engineer | React UI, approval and task experience, PWA | accessible interface, API client, UX tests | Core, all domain owners | Architect + UX acceptance |
| 9. Desktop / Integration & QA Engineer | Tauri shell, packaging, cross-system testing | desktop bridge, E2E suites, release evidence | all roles | Architect / release owner |

## RACI summary

A = accountable, R = responsible, C = consulted, I = informed.

| Workstream | Architect/Product Owner | Role owner | Security/QA |
|---|---|---|---|
| PRD/scope | A/R | C | C |
| ADR/architecture | A/R | C | C |
| Module implementation | A | R | C |
| Module contract | A | R | C |
| Cross-module integration | A | R | R |
| Threat model and security tests | A | R | R |
| Release readiness | A | R | R |

## Operating rules
- Every subsystem has exactly one named role owner and one approver.
- No role changes shared contracts unilaterally.
- Work must include contract changes, tests, migrations and docs in one reviewable deliverable.
- Parallel work is limited to modules with stable contracts.
- The architect resolves conflicts via ADR, not informal preference.
- No self-approval for security-sensitive or execution-boundary changes.

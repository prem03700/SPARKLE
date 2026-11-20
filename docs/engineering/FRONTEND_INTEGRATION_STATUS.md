# Frontend integration status — 2026-11-17

## Current live frontend

The maintained React application is `frontend/` (not the archived generated UI project). It uses React, TypeScript and Vite. The baseline TypeScript check and production build passed before and after the Agent Workspace addition.

## Implemented UI slices

- Local browser session bootstrap and health status.
- Explicit local identity and purpose-scoped consent controls.
- Consent-gated conversations with idempotent turn submission.
- User-reviewed memory proposals, active memory search and deletion.
- Local knowledge source/document ingestion, evidence-linked claims and verification.
- Governance proposals, approval/rejection, explicit execution confirmation, capability grants, approved workspaces and audit metadata.
- Agent registry and durable workflow workspace: read registered agent manifests, submit a bounded `TaskSubmission`, explicitly run workflow, request cancellation, and poll durable workflow/task status.

## Workflow UI contract

The Agent Workspace uses only the backend's actual routes:
- `GET /api/v1/agents`
- `POST /api/v1/workflows`
- `POST /api/v1/workflows/{workflow_id}/run`
- `GET /api/v1/workflows/{workflow_id}`
- `POST /api/v1/workflows/{workflow_id}/cancel`

There is no workflow-list endpoint in the current API. Consequently, the page tracks IDs created during the current page session; it does not claim to load historical workflows across browser restarts. The backend does not currently publish a WebSocket execution event protocol, so the UI polls persisted workflow state while active and does not simulate live logs.

The workflow submission payload leaves `memory_access`, `memory_proposals` and `action_proposals` absent by default. User-specific access must be separately configured and authorized. No generic shell or privileged action endpoint is exposed by the frontend.

## Known frontend gaps

- No full multi-route navigation / 14-workspace shell yet.
- No task/history list endpoint, so old workflow IDs cannot be enumerated by the UI.
- No WebSocket event stream contract; status polling is used.
- No automated Vitest or Playwright suite is configured yet.
- Agent registry currently displays manifests; workflow planner decides actual task/agent allocation.
- Research, learning, coding, R&D, automation, system settings, and dedicated audit timeline surfaces are not yet separate workspaces.

## Verification

- `cd frontend && npm run typecheck`: passed.
- `cd frontend && npm run build`: passed after Agent Workspace implementation.
- Backend pytest initially failed during plugin loading because a globally installed ROS `launch_testing` plugin imports missing `osrf_pycommon`. With `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, tests began executing and emitted failures; the complete result was not captured in this run. Do not claim backend tests passed based on this run.


## Workflow history API — 2026-11-17 continuation

Added a durable, bounded workflow-history endpoint:

- `GET /api/v1/workflows?limit=50&offset=0`
- Response: `{ items: WorkflowResponse[], limit: number, offset: number }`
- Ordering: most recently updated first, with workflow ID as a deterministic tie-breaker.
- Bounds: `limit` 1–100; `offset` >= 0.
- Access: protected by the existing local browser session middleware; no new privilege or execution capability is introduced.

Implementation:
- `WorkflowStore.list_workflow_ids` reads persisted workflow IDs using bounded SQL pagination.
- `OrchestrationService.list_workflows` materializes each ID through the existing response contract.
- `GET /workflows` is registered before the dynamic workflow-ID route.
- Agent Workspace loads persisted history at mount and refreshes the latest 50 records during active execution.

Verification:
- Workflow listing persistence/pagination test passed.
- Authenticated workflow-history endpoint test passed; unauthenticated request correctly returns 401.
- Frontend TypeScript check passed.
- Frontend production build passed.

The endpoint is paginated, but the current Agent Workspace UI loads only the first 50 records. A load-older control and deeper navigation are follow-up UX work.


## Frontend automated test foundation — 2026-11-17 continuation

Added:
- Vitest with jsdom environment.
- React Testing Library and user-event dependencies for upcoming component tests.
- Three API-client unit tests covering session bootstrap, bearer-token attachment, failure-closed behavior and JSON content type.
- Playwright with Chromium and a mocked API contract harness for deterministic browser tests.
- Two browser tests: persisted workflow history appears on page load; a user can submit a workflow and explicitly run it.
- Root ignore rules for Playwright reports and test artifacts.

Verification results:
- `npm run test`: 3 passed.
- `npm run test:e2e`: 2 passed in Chromium.
- `npm run typecheck`: passed.
- `npm run build`: passed.

Scope limitation: Playwright tests currently mock the backend API. They validate browser behavior and frontend request flow, not a complete live-backend deployment. The backend history route is separately covered by an authenticated TestClient test, and the store/service pagination behavior is covered by an orchestration unit test.


## Unified 14-workspace navigation shell — 2026-11-17 continuation

Added React Router and replaced the long single-page scroll with a responsive application shell:
- Fixed desktop sidebar with four navigation groups and mobile slide-in navigation.
- 14 named workspace routes.
- Dashboard launcher for six currently connected areas.
- Live/partial/planned status indicators in the navigation.
- Dedicated Audit Timeline backed by `GET /api/v1/governance/audit?limit=100`.
- System Settings currently exposes only identity and consent controls; this limitation is stated in the UI.
- Task Manager links to the current workflow task graph in Agent Workspace; a separate task-board API is not available.
- Research, Learning, Coding, R&D and Automation routes are explicit non-functional placeholders that identify missing backend contracts. They do not simulate data or actions.

Current navigation status:
- Connected: AI Conversation, Personal Memory, Knowledge Library, Agent Workspace, Security & Permissions, Audit Timeline.
- Partial: Dashboard, Task Manager, System Settings.
- Planned: Research Workspace, Learning Workspace, Coding Workspace, R&D Workspace, Automation Manager.

Verification:
- TypeScript check passed.
- Vitest: 3 passed.
- Playwright Chromium: 3 passed, including 390px mobile navigation, all 14 route links, persisted workflow history, and submit/run flow.
- Production build passed.

The browser tests use mocked API fixtures. They validate navigation and client behavior, not a full live-backend browser deployment. Accessibility still needs dedicated automated axe checks and keyboard/screen-reader review; do not mark accessibility complete yet.


## Automated accessibility checks — 2026-11-17 continuation

Added `@axe-core/playwright` and automated WCAG 2 AA checks for the Dashboard and Agent Workspace. The first scan found insufficient contrast in sidebar group labels/footer metadata and a missing level-one page heading. Both defects were corrected; the same axe scan then passed with zero reported violations on both routes.

This is a scoped automated scan, not a complete accessibility certification. Remaining routes, keyboard-only workflows, focus management, screen-reader behavior, and manual contrast review still require coverage.


The axe scan was expanded to all 14 workspace routes. All 14 routes passed with zero axe-reported violations in the mocked-browser environment. This remains automated static accessibility coverage; keyboard, screen-reader, and live-data behavior still need manual review.

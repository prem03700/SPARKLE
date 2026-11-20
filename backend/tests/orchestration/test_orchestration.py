import asyncio
from pathlib import Path

import pytest
from alembic.config import Config

from alembic import command
from sparkle.orchestration.agents import AgentRegistry
from sparkle.orchestration.contracts import TaskSubmission
from sparkle.orchestration.service import OrchestrationService
from sparkle.orchestration.store import WorkflowStore


def service(tmp_path):
    database_path = tmp_path / "agent.db"
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.attributes["database_url"] = f"sqlite:///{database_path}"
    command.upgrade(config, "head")
    return OrchestrationService(store=WorkflowStore(str(database_path)))


def test_registry_has_ten_least_privilege_manifests():
    registry = AgentRegistry()
    assert len(registry.list()) == 10
    assert all(x["requires_governance"] for x in registry.list())
    assert all(not x["allowed_tools"] for x in registry.list())


def test_multi_agent_workflow_respects_dependencies_and_checkpoints(tmp_path):
    svc = service(tmp_path)
    first = svc.submit(
        TaskSubmission(goal="Assess a new product launch plan", idempotency_key="launch-plan-001")
    )
    assert first["state"] == "QUEUED"
    done = asyncio.run(svc.run(first["workflow_id"]))
    assert done["state"] == "SUCCEEDED"
    assert done["result"]["validated"] is True
    assert done["result"]["task_count"] == 10
    assert {t["agent_id"] for t in done["tasks"]} == {
        "personal_assistant",
        "research",
        "knowledge",
        "learning",
        "coding",
        "planning",
        "execution",
        "automation",
        "communication",
        "rnd",
    }
    by_agent = {t["agent_id"]: t for t in done["tasks"]}
    assert by_agent["knowledge"]["dependencies"] == [by_agent["research"]["task_id"]]
    assert all(t["state"] == "SUCCEEDED" for t in done["tasks"])
    assert svc.get(first["workflow_id"])["result"] == done["result"]


def test_idempotent_submission_returns_same_workflow(tmp_path):
    svc = service(tmp_path)
    req = TaskSubmission(goal="Prepare an implementation roadmap", idempotency_key="roadmap-001")
    a = svc.submit(req)
    b = svc.submit(req)
    assert a["workflow_id"] == b["workflow_id"]
    assert len(b["tasks"]) == 10


def test_workflow_history_is_persistent_and_paginated(tmp_path):
    svc = service(tmp_path)
    submitted = [
        svc.submit(TaskSubmission(
            goal=f"Create workflow history record number {index}",
            idempotency_key=f"history-list-{index:03d}",
        ))
        for index in range(5)
    ]

    first_page = svc.list_workflows(limit=2, offset=0)
    second_page = svc.list_workflows(limit=2, offset=2)
    third_page = svc.list_workflows(limit=2, offset=4)

    assert len(first_page) == 2
    assert len(second_page) == 2
    assert len(third_page) == 1
    page_ids = {
        item["workflow_id"]
        for page in (first_page, second_page, third_page)
        for item in page
    }
    assert page_ids == {item["workflow_id"] for item in submitted}
    assert all(item["tasks"] for item in first_page + second_page + third_page)


def test_retry_recovers_transient_agent_failure(tmp_path):
    svc = service(tmp_path)
    import multiprocessing

    calls = multiprocessing.get_context("fork").Value("i", 0)
    original = svc.runtime.handlers["research"]

    def flaky(inp):
        with calls.get_lock():
            calls.value += 1
            current = calls.value
        if current == 1:
            raise RuntimeError("temporary provider outage")
        return original(inp)

    svc.runtime.register_handler("research", flaky)
    queued = svc.submit(
        TaskSubmission(goal="Research resilient queue design", idempotency_key="retry-001")
    )
    result = asyncio.run(svc.run(queued["workflow_id"]))
    assert result["state"] == "SUCCEEDED"
    assert calls.value == 2


def test_cancellation_is_persisted(tmp_path):
    svc = service(tmp_path)
    queued = svc.submit(TaskSubmission(goal="Draft a project plan", idempotency_key="cancel-001"))
    cancelled = svc.cancel(queued["workflow_id"])
    assert cancelled["state"] == "CANCELLED"
    assert all(t["state"] == "CANCELLED" for t in cancelled["tasks"])


def test_idempotency_key_cannot_be_reused_for_different_goal(tmp_path):
    from sparkle.orchestration.service import OrchestrationError

    svc = service(tmp_path)
    svc.submit(TaskSubmission(goal="Build the initial roadmap", idempotency_key="same-key-001"))
    with pytest.raises(OrchestrationError):
        svc.submit(
            TaskSubmission(goal="Different unrelated request", idempotency_key="same-key-001")
        )


def test_dependency_resolver_rejects_cycles():
    import json

    from sparkle.orchestration.components import DependencyResolver

    tasks = [
        {"task_id": "a", "dependencies_json": json.dumps(["b"])},
        {"task_id": "b", "dependencies_json": json.dumps(["a"])},
    ]
    with pytest.raises(ValueError, match="cycle"):
        DependencyResolver().validate_acyclic(tasks)


def test_permanent_failure_abandons_downstream_tasks(tmp_path):
    svc = service(tmp_path)

    def broken(_):
        raise ValueError("permanent test failure")

    svc.runtime.register_handler("planning", broken)
    queued = svc.submit(
        TaskSubmission(goal="Exercise permanent failure recovery", idempotency_key="failure-001")
    )
    from sparkle.orchestration.service import OrchestrationError

    with pytest.raises(OrchestrationError):
        asyncio.run(svc.run(queued["workflow_id"]))
    final = svc.get(queued["workflow_id"])
    assert final["state"] == "FAILED"
    assert sum(t["state"] == "ABANDONED" for t in final["tasks"]) == 9


def test_task_lease_is_exclusive_and_heartbeat_extends_it(tmp_path):
    svc = service(tmp_path)
    queued = svc.submit(
        TaskSubmission(
            goal="Check exclusive task lease ownership", idempotency_key="lease-exclusive-001"
        )
    )
    task_id = queued["tasks"][0]["task_id"]
    first = svc.store.claim_task(task_id, "worker-one", 30)
    assert first is not None
    assert first["state"] == "RUNNING"
    assert svc.store.claim_task(task_id, "worker-two", 30) is None
    assert svc.store.heartbeat_task(task_id, "worker-one", 30) is True
    assert svc.store.heartbeat_task(task_id, "worker-two", 30) is False
    svc.store.release_lease(task_id, "worker-one")


def test_expired_worker_lease_is_recovered(tmp_path):
    svc = service(tmp_path)
    queued = svc.submit(
        TaskSubmission(goal="Recover an expired worker lease", idempotency_key="lease-recovery-001")
    )
    task_id = queued["tasks"][0]["task_id"]
    claimed = svc.store.claim_task(task_id, "crashed-worker", 30)
    assert claimed is not None
    with svc.store.connect() as connection:
        connection.execute(
            "UPDATE agent_tasks SET lease_expires_at='2000-01-01T00:00:00+00:00' WHERE task_id=?",
            (task_id,),
        )
    assert task_id in svc.store.recover_expired_leases()
    recovered = svc.store.get(queued["workflow_id"])["tasks"][0]
    assert recovered["state"] == "QUEUED"
    assert recovered["lease_owner"] is None


def test_agent_handler_executes_in_separate_process(tmp_path):
    import os

    svc = service(tmp_path)
    svc.runtime.register_handler("planning", lambda _: {"pid": os.getpid()})
    queued = svc.submit(
        TaskSubmission(
            goal="Verify isolated process execution", idempotency_key="worker-isolation-001"
        )
    )
    result = asyncio.run(svc.run(queued["workflow_id"]))
    planning = next(task for task in result["tasks"] if task["agent_id"] == "planning")
    assert planning["output"]["pid"] != os.getpid()


def test_running_worker_can_be_cancelled(tmp_path):
    import time

    svc = service(tmp_path)

    def slow_handler(_):
        time.sleep(10)
        return {"finished": True}

    svc.runtime.register_handler("planning", slow_handler)
    queued = svc.submit(
        TaskSubmission(
            goal="Verify cancellation of a running isolated worker",
            idempotency_key="worker-cancel-001",
        )
    )

    async def scenario():
        run_task = asyncio.create_task(svc.run(queued["workflow_id"]))
        for _ in range(50):
            state = svc.store.get(queued["workflow_id"])["tasks"][0]["state"]
            if state == "RUNNING":
                break
            await asyncio.sleep(0.05)
        else:
            raise AssertionError("worker did not enter RUNNING")
        svc.cancel(queued["workflow_id"])
        return await asyncio.wait_for(run_task, timeout=5)

    result = asyncio.run(scenario())
    assert result["state"] == "CANCELLED"
    assert result["tasks"][0]["state"] == "CANCELLED"


def test_workflow_resumes_after_expired_worker_crash(tmp_path):
    svc = service(tmp_path)
    queued = svc.submit(
        TaskSubmission(
            goal="Resume a workflow after a worker process crash",
            idempotency_key="worker-crash-resume-001",
        )
    )
    planning_id = next(
        task["task_id"] for task in queued["tasks"] if task["agent_id"] == "planning"
    )
    assert svc.store.claim_task(planning_id, "crashed-worker", 30) is not None
    with svc.store.connect() as connection:
        connection.execute(
            "UPDATE agent_tasks SET lease_expires_at='2000-01-01T00:00:00+00:00' WHERE task_id=?",
            (planning_id,),
        )
    svc.checkpointer.checkpoint_workflow(queued["workflow_id"], "RUNNING")
    resumed = asyncio.run(svc.run(queued["workflow_id"]))
    assert resumed["state"] == "SUCCEEDED"
    assert all(task["state"] == "SUCCEEDED" for task in resumed["tasks"])
    planning = next(task for task in resumed["tasks"] if task["agent_id"] == "planning")
    assert planning["attempt"] == 2


def test_workflow_and_task_graph_are_created_atomically(tmp_path):
    svc = service(tmp_path)
    with pytest.raises(KeyError):
        svc.store.create_workflow_with_tasks(
            "workflow-atomic-001",
            "atomic-001",
            "Atomic submission test",
            {"max_retries": 1},
            [{"task_id": "task-atomic-001"}],
        )
    assert svc.store.get("workflow-atomic-001") is None
    assert svc.store.create_workflow_with_tasks(
        "workflow-atomic-002",
        "atomic-002",
        "Valid atomic submission",
        {"max_retries": 1},
        [
            {
                "task_id": "task-atomic-002",
                "agent_id": "research",
                "objective": "Research",
                "input": {},
                "dependencies": [],
                "depth": 0,
                "idempotency_key": "atomic-002:research",
            }
        ],
    )[0]["state"] == "QUEUED"


def test_workflow_memory_context_is_opt_in_and_agent_identity_is_task_bound(tmp_path):
    calls = []

    def provider(*, agent_id, scope, query, limit):
        calls.append((agent_id, scope, query, limit))
        return [{"memory_id": "approved-memory", "content": "grant-filtered fact"}]

    database_path = tmp_path / "memory-context.db"
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.attributes["database_url"] = f"sqlite:///{database_path}"
    command.upgrade(config, "head")
    svc = OrchestrationService(
        store=WorkflowStore(str(database_path)),
        memory_context_provider=provider,
    )

    def inspect_context(inp):
        return {"authorized_memory_context": inp.get("authorized_memory_context", [])}

    svc.runtime.register_handler("planning", inspect_context)
    queued = svc.submit(
        TaskSubmission(
            goal="Run a workflow with explicitly requested memory context",
            idempotency_key="memory-context-opt-in-001",
            memory_access={"scope": "personal", "query": "robotics", "limit": 3},
        )
    )
    result = asyncio.run(svc.run(queued["workflow_id"]))
    assert result["state"] == "SUCCEEDED"
    assert len(calls) == 10
    assert {item[0] for item in calls} == {task["agent_id"] for task in result["tasks"]}
    assert all(item[1:] == ("personal", "robotics", 3) for item in calls)
    planning = next(task for task in result["tasks"] if task["agent_id"] == "planning")
    assert planning["output"]["authorized_memory_context"] == [
        {"memory_id": "approved-memory", "content": "grant-filtered fact"}
    ]


def test_workflow_does_not_load_memory_without_explicit_opt_in(tmp_path):
    calls = []

    def provider(**kwargs):
        calls.append(kwargs)
        return []

    database_path = tmp_path / "no-memory-context.db"
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.attributes["database_url"] = f"sqlite:///{database_path}"
    command.upgrade(config, "head")
    svc = OrchestrationService(
        store=WorkflowStore(str(database_path)),
        memory_context_provider=provider,
    )
    queued = svc.submit(
        TaskSubmission(
            goal="Run a workflow without requesting personal memory",
            idempotency_key="memory-context-opt-out-001",
        )
    )
    result = asyncio.run(svc.run(queued["workflow_id"]))
    assert result["state"] == "SUCCEEDED"
    assert calls == []


def test_user_context_cannot_forge_authorized_memory_context():
    with pytest.raises(ValueError, match="reserved"):
        TaskSubmission(
            goal="Attempt to forge internal memory context",
            context={"authorized_memory_context": [{"content": "forged"}]},
            idempotency_key="memory-context-forge-001",
        )


def test_idempotency_key_binds_memory_access_and_context(tmp_path):
    from sparkle.orchestration.service import OrchestrationError

    svc = service(tmp_path)
    original = TaskSubmission(
        goal="Create a personal research execution plan",
        context={"project": "robotics"},
        memory_access={"scope": "personal", "query": "robotics", "limit": 4},
        idempotency_key="memory-access-idempotency-001",
    )
    first = svc.submit(original)
    assert svc.submit(original)["workflow_id"] == first["workflow_id"]

    with pytest.raises(OrchestrationError, match="idempotency key"):
        svc.submit(
            TaskSubmission(
                goal=original.goal,
                context=original.context,
                memory_access={"scope": "personal", "query": "semiconductors", "limit": 4},
                idempotency_key=original.idempotency_key,
            )
        )


def test_memory_authorization_denial_is_not_retried(tmp_path):
    from sparkle.orchestration.service import OrchestrationAuthorizationError, OrchestrationError

    calls = []

    def denied_provider(**kwargs):
        calls.append(kwargs["agent_id"])
        raise OrchestrationAuthorizationError("agent memory access denied")

    database_path = tmp_path / "memory-denied.db"
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.attributes["database_url"] = f"sqlite:///{database_path}"
    command.upgrade(config, "head")
    svc = OrchestrationService(
        store=WorkflowStore(str(database_path)),
        memory_context_provider=denied_provider,
    )
    queued = svc.submit(
        TaskSubmission(
            goal="Fail closed when a memory grant is missing",
            memory_access={"scope": "personal", "query": "private", "limit": 2},
            budget={"max_retries": 4},
            idempotency_key="memory-denial-no-retry-001",
        )
    )
    with pytest.raises(OrchestrationError):
        asyncio.run(svc.run(queued["workflow_id"]))
    assert len(calls) == 1


def test_workflow_agent_proposals_require_explicit_opt_in_and_use_persisted_agent_identity(tmp_path):
    authorizations = []
    persisted = []

    def authorize(*, agent_id, scope):
        authorizations.append((agent_id, scope))

    def persist(*, agent_id, task_id, scope, proposals, max_proposals):
        persisted.append((agent_id, task_id, scope, proposals, max_proposals))
        return ["proposal-" + task_id]

    database_path = tmp_path / "agent-proposals.db"
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.attributes["database_url"] = f"sqlite:///{database_path}"
    command.upgrade(config, "head")
    svc = OrchestrationService(
        store=WorkflowStore(str(database_path)),
        memory_proposal_authorizer=authorize,
        memory_proposal_persistor=persist,
    )

    def proposal_handler(_):
        return {
            "summary": "Research complete",
            "memory_proposals": [{
                "content": "A new candidate fact.",
                "category": "semantic",
                "sensitivity": "normal",
                "confidence": 0.8,
            }],
        }

    svc.runtime.register_handler("planning", proposal_handler)
    queued = svc.submit(
        TaskSubmission(
            goal="Research and propose a candidate memory",
            memory_proposals={"scope": "personal", "max_proposals": 2},
            idempotency_key="agent-proposals-opt-in-001",
        )
    )
    result = asyncio.run(svc.run(queued["workflow_id"]))
    assert result["state"] == "SUCCEEDED"
    assert len(authorizations) == 10
    assert {agent for agent, scope in authorizations} == {task["agent_id"] for task in result["tasks"]}
    assert len(persisted) == 1
    agent_id, task_id, scope, proposals, maximum = persisted[0]
    assert agent_id == "planning"
    assert task_id == next(task["task_id"] for task in result["tasks"] if task["agent_id"] == "planning")
    assert scope == "personal" and maximum == 2 and len(proposals) == 1
    planning = next(task for task in result["tasks"] if task["agent_id"] == "planning")
    assert planning["output"]["memory_proposals_submitted"] == ["proposal-" + task_id]
    assert "memory_proposals" not in planning["output"]


def test_agent_output_proposals_are_discarded_without_workflow_opt_in(tmp_path):
    persisted = []

    database_path = tmp_path / "agent-proposals-no-opt-in.db"
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.attributes["database_url"] = f"sqlite:///{database_path}"
    command.upgrade(config, "head")
    svc = OrchestrationService(
        store=WorkflowStore(str(database_path)),
        memory_proposal_persistor=lambda **kwargs: persisted.append(kwargs) or [],
    )
    svc.runtime.register_handler(
        "planning",
        lambda _: {"summary": "done", "memory_proposals": [{"content": "must not persist"}]},
    )
    queued = svc.submit(
        TaskSubmission(
            goal="Complete a workflow without memory proposal authorization",
            idempotency_key="agent-proposals-no-opt-in-001",
        )
    )
    result = asyncio.run(svc.run(queued["workflow_id"]))
    assert result["state"] == "SUCCEEDED"
    assert persisted == []
    planning = next(task for task in result["tasks"] if task["agent_id"] == "planning")
    assert "memory_proposals" not in planning["output"]


def test_agent_memory_proposal_end_to_end_stays_pending_until_user_approval(tmp_path, monkeypatch):
    from sqlalchemy import create_engine, select, text
    from sqlalchemy.orm import sessionmaker

    from sparkle.common.types import Sensitivity
    from sparkle.identity.contracts import ConsentDecision, ConsentPurpose, ConsentWrite, ProfileCreate
    from sparkle.identity.service import identity_service
    from sparkle.memory.grants import AgentGrantCreate, agent_memory_grants
    from sparkle.memory.models import MemoryRow, MemoryVersion
    from sparkle.memory.service import memory_service
    from sparkle.memory.types import MemoryCategory, MemoryStatus

    database_path = tmp_path / "proposal-end-to-end.db"
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.attributes["database_url"] = f"sqlite:///{database_path}"
    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{database_path}", connect_args={"check_same_thread": False})
    test_sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr("sparkle.db.session.SessionLocal", test_sessions)

    with test_sessions() as db:
        identity_service.create_profile(db, ProfileCreate(display_name="Orchestration Test"))
        identity_service.record_consent(
            db,
            ConsentWrite(
                purpose=ConsentPurpose.MEMORY_PERSISTENCE,
                scope="local",
                decision=ConsentDecision.GRANTED,
                confirmed_by_user=True,
            ),
        )
        for agent in AgentRegistry().list():
            agent_memory_grants.create(
                db,
                AgentGrantCreate(
                    agent_id=agent["id"],
                    scope="personal",
                    categories=[MemoryCategory.SEMANTIC],
                    max_sensitivity=Sensitivity.NORMAL,
                    can_read=False,
                    can_propose=True,
                ),
            )

    svc = OrchestrationService(store=WorkflowStore(str(database_path)))

    def research_handler(_):
        return {
            "summary": "Candidate fact extracted",
            "memory_proposals": [{
                "content": "A validated robotics test candidate requires calibration evidence.",
                "category": "semantic",
                "sensitivity": "normal",
                "confidence": 0.91,
            }],
        }

    svc.runtime.register_handler("planning", research_handler)
    queued = svc.submit(
        TaskSubmission(
            goal="Run a governed workflow and submit a memory candidate",
            memory_proposals={"scope": "personal", "max_proposals": 2},
            idempotency_key="proposal-e2e-001",
        )
    )
    result = asyncio.run(svc.run(queued["workflow_id"]))
    assert result["state"] == "SUCCEEDED"
    planning = next(task for task in result["tasks"] if task["agent_id"] == "planning")
    proposal_id = planning["output"]["memory_proposals_submitted"][0]

    with test_sessions() as db:
        row = db.scalar(select(MemoryRow).where(MemoryRow.memory_id == proposal_id))
        version = db.scalar(select(MemoryVersion).where(MemoryVersion.memory_id == proposal_id))
        assert row is not None and row.status == MemoryStatus.PROPOSED.value
        assert version is not None and version.created_by == "agent:planning"
        assert db.execute(
            text("SELECT count(*) FROM mem_fts WHERE mem_fts MATCH :query"),
            {"query": '"calibration"'},
        ).scalar_one() == 0
        approved = memory_service.approve(db, proposal_id)
        assert approved.status == MemoryStatus.ACTIVE
        assert memory_service.search(db, "calibration")
    engine.dispose()


def test_workflow_recovers_agent_proposal_persistence_after_worker_checkpoint(tmp_path):
    authorizations = []
    persisted = []

    database_path = tmp_path / "agent-proposal-recovery.db"
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.attributes["database_url"] = f"sqlite:///{database_path}"
    command.upgrade(config, "head")
    svc = OrchestrationService(
        store=WorkflowStore(str(database_path)),
        memory_proposal_authorizer=lambda **kwargs: authorizations.append(kwargs),
        memory_proposal_persistor=lambda **kwargs: persisted.append(kwargs) or ["recovered-proposal"],
    )
    queued = svc.submit(
        TaskSubmission(
            goal="Recover an agent proposal after a worker checkpoint",
            memory_proposals={"scope": "personal", "max_proposals": 1},
            idempotency_key="agent-proposal-recovery-001",
        )
    )
    planning = next(task for task in queued["tasks"] if task["agent_id"] == "planning")
    raw = {
        "summary": "worker checkpointed before proposal adapter finished",
        "memory_proposals": [{
            "content": "A recoverable candidate.",
            "category": "semantic",
            "sensitivity": "normal",
        }],
    }
    svc.store.transition(planning["task_id"], "SUCCEEDED", output=raw, attempt=1)

    result = asyncio.run(svc.run(queued["workflow_id"]))
    assert result["state"] == "SUCCEEDED"
    assert len(authorizations) == 10
    assert {item["agent_id"] for item in authorizations} == {task["agent_id"] for task in result["tasks"]}
    assert len(persisted) == 1
    recovered = next(task for task in result["tasks"] if task["agent_id"] == "planning")
    assert recovered["output"]["memory_proposals_submitted"] == ["recovered-proposal"]
    assert "memory_proposals" not in recovered["output"]


def test_invalid_agent_result_cannot_persist_memory_proposals(tmp_path):
    from sparkle.orchestration.service import OrchestrationError

    persisted = []
    database_path = tmp_path / "invalid-agent-result.db"
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.attributes["database_url"] = f"sqlite:///{database_path}"
    command.upgrade(config, "head")
    svc = OrchestrationService(
        store=WorkflowStore(str(database_path)),
        memory_proposal_authorizer=lambda **kwargs: None,
        memory_proposal_persistor=lambda **kwargs: persisted.append(kwargs) or [],
    )
    svc.runtime.register_handler(
        "planning",
        lambda _: {
            "_error": "invalid output",
            "memory_proposals": [{
                "content": "Must not be persisted.",
                "category": "semantic",
                "sensitivity": "normal",
            }],
        },
    )
    queued = svc.submit(
        TaskSubmission(
            goal="Reject invalid agent output before proposal persistence",
            memory_proposals={"scope": "personal", "max_proposals": 1},
            idempotency_key="invalid-agent-output-proposals-001",
        )
    )
    with pytest.raises(OrchestrationError):
        asyncio.run(svc.run(queued["workflow_id"]))
    assert persisted == []


def test_agent_action_proposals_require_workflow_opt_in_and_are_sanitized(tmp_path):
    submitted = []
    def persist(*, agent_id, task_id, workspace_id, proposals, max_proposals):
        submitted.append((agent_id, task_id, workspace_id, proposals, max_proposals))
        return [f"action-{task_id}-{index}" for index, _ in enumerate(proposals)]

    svc = service(tmp_path)
    svc.action_proposal_persistor = persist
    original = svc.runtime.handlers["coding"]
    def with_actions(inp):
        result = original(inp)
        result["action_proposals"] = [{
            "action_type": "read_file", "adapter": "fs.read_file",
            "parameters": {"path": "README.md"},
            "rationale_summary": "Inspect project documentation",
        }]
        return result
    svc.runtime.register_handler("coding", with_actions)
    queued = svc.submit(TaskSubmission(
        goal="Review this codebase and identify architecture risks",
        idempotency_key="agent-actions-opt-in-001",
        action_proposals={"workspace_id": "workspace-project", "max_proposals": 2},
    ))
    done = asyncio.run(svc.run(queued["workflow_id"]))
    coding = next(task for task in done["tasks"] if task["agent_id"] == "coding")
    assert len(submitted) == 1
    assert submitted[0][0] == "coding"
    assert submitted[0][1] == coding["task_id"]
    assert submitted[0][2] == "workspace-project"
    assert coding["output"]["action_proposals_submitted"] == [f"action-{coding['task_id']}-0"]
    assert "action_proposals" not in coding["output"]


def test_agent_action_proposals_are_discarded_without_workflow_opt_in(tmp_path):
    submitted = []
    svc = service(tmp_path)
    svc.action_proposal_persistor = lambda **kwargs: submitted.append(kwargs) or []
    original = svc.runtime.handlers["coding"]
    def with_actions(inp):
        result = original(inp)
        result["action_proposals"] = [{"adapter": "fs.write_file", "parameters": {}}]
        return result
    svc.runtime.register_handler("coding", with_actions)
    queued = svc.submit(TaskSubmission(
        goal="Review this codebase and identify architecture risks",
        idempotency_key="agent-actions-no-opt-in-001",
    ))
    done = asyncio.run(svc.run(queued["workflow_id"]))
    coding = next(task for task in done["tasks"] if task["agent_id"] == "coding")
    assert done["state"] == "SUCCEEDED"
    assert submitted == []
    assert "action_proposals" not in coding["output"]
    assert "action_proposals_submitted" not in coding["output"]


def test_workflow_recovers_agent_action_proposal_persistence_after_worker_checkpoint(tmp_path):
    persisted = []
    database_path = tmp_path / "agent-action-proposal-recovery.db"
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.attributes["database_url"] = f"sqlite:///{database_path}"
    command.upgrade(config, "head")
    svc = OrchestrationService(
        store=WorkflowStore(str(database_path)),
        action_proposal_persistor=lambda **kwargs: persisted.append(kwargs) or ["recovered-action"],
    )
    queued = svc.submit(TaskSubmission(
        goal="Recover a governed action proposal after a worker checkpoint",
        action_proposals={"workspace_id": "workspace-project", "max_proposals": 1},
        idempotency_key="agent-action-proposal-recovery-001",
    ))
    planning = next(task for task in queued["tasks"] if task["agent_id"] == "planning")
    raw = {
        "summary": "worker checkpointed before Governance persistence finished",
        "action_proposals": [{
            "action_type": "read_file", "adapter": "fs.read_file",
            "parameters": {"path": "README.md"},
            "rationale_summary": "Inspect project documentation",
        }],
    }
    svc.store.transition(planning["task_id"], "SUCCEEDED", output=raw, attempt=1)

    result = asyncio.run(svc.run(queued["workflow_id"]))
    assert result["state"] == "SUCCEEDED"
    assert len(persisted) == 1
    assert persisted[0]["agent_id"] == "planning"
    assert persisted[0]["task_id"] == planning["task_id"]
    assert persisted[0]["workspace_id"] == "workspace-project"
    recovered = next(task for task in result["tasks"] if task["agent_id"] == "planning")
    assert recovered["output"]["action_proposals_submitted"] == ["recovered-action"]
    assert "action_proposals" not in recovered["output"]

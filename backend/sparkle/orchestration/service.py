"""Workflow planning, dispatch, dependency resolution, validation and bounded recovery."""

import json
from uuid import uuid4

from sparkle.orchestration.agents import AgentRegistry
from sparkle.orchestration.components import (
    AgentManifestManager,
    DependencyResolver,
    ExecutionCheckpointer,
    ResultValidator,
    RetryManager,
    TaskDispatcher,
    TaskPlanner,
    TaskScheduler,
)
from sparkle.orchestration.contracts import TaskSubmission
from sparkle.orchestration.runtime import AgentRuntime
from sparkle.orchestration.store import WorkflowStore
from sparkle.orchestration.supervisor import WorkerSupervisor


class OrchestrationError(ValueError):
    pass


class OrchestrationAuthorizationError(OrchestrationError):
    """Non-retryable authorization failure at the trusted orchestration boundary."""

    retryable = False


class OrchestrationPermanentError(OrchestrationError):
    """Non-retryable invalid agent output or proposal contract."""

    retryable = False


class OrchestrationService:
    def __init__(
        self,
        store=None,
        runtime=None,
        registry=None,
        memory_context_provider=None,
        memory_proposal_authorizer=None,
        memory_proposal_persistor=None,
        action_proposal_persistor=None,
    ):
        self.registry = registry or AgentRegistry()
        self.manifests = AgentManifestManager(self.registry)
        self.store = store or WorkflowStore()
        self.checkpointer = ExecutionCheckpointer(self.store)
        self.runtime = runtime or AgentRuntime(self.store, self.registry)
        self.supervisor = WorkerSupervisor(self.store, self.runtime)
        self.dependencies = DependencyResolver()
        self.scheduler = TaskScheduler(self.manifests)
        self.planner = TaskPlanner(self.manifests)
        self.dispatcher = TaskDispatcher()
        self.validator = ResultValidator()
        self.retries = RetryManager()
        self.memory_context_provider = memory_context_provider or self._authorized_memory_context
        self.memory_proposal_authorizer = (
            memory_proposal_authorizer or self._authorize_agent_proposals
        )
        self.memory_proposal_persistor = memory_proposal_persistor or self._persist_agent_proposals
        self.action_proposal_persistor = (
            action_proposal_persistor or self._persist_agent_action_proposals
        )

    def submit(self, request: TaskSubmission):
        workflow_id = str(uuid4())
        budget = request.budget.model_dump()
        try:
            plan = self.planner.create_plan(request.goal, request.budget)
        except ValueError as exc:
            raise OrchestrationError(str(exc)) from exc
        ids = {task.id: str(uuid4()) for task in plan.subtasks}
        tasks = [
            {
                "task_id": ids[planned.id],
                "agent_id": planned.agent_id,
                "objective": planned.objective,
                "input": {
                    "goal": request.goal,
                    "context": request.context,
                    "memory_access": request.memory_access.model_dump()
                    if request.memory_access
                    else None,
                    "memory_proposals": request.memory_proposals.model_dump()
                    if request.memory_proposals
                    else None,
                    "action_proposals": request.action_proposals.model_dump()
                    if request.action_proposals
                    else None,
                },
                "dependencies": [ids[dep] for dep in planned.depends_on],
                "depth": planned.depth,
                "idempotency_key": f"{request.idempotency_key}:{planned.id}",
            }
            for planned in plan.subtasks
        ]
        self.dependencies.validate_acyclic(
            [
                {"task_id": task["task_id"], "dependencies_json": json.dumps(task["dependencies"])}
                for task in tasks
            ]
        )
        workflow, created = self.store.create_workflow_with_tasks(
            workflow_id, request.idempotency_key, request.goal, budget, tasks
        )
        if not created:
            existing = self.store.get(workflow["workflow_id"])
            expected_inputs = sorted(
                json.dumps(task["input"], sort_keys=True, separators=(",", ":")) for task in tasks
            )
            actual_inputs = sorted(
                json.dumps(json.loads(task["input_json"]), sort_keys=True, separators=(",", ":"))
                for task in existing["tasks"]
            )
            same_request = (
                workflow["goal"] == request.goal
                and json.loads(workflow["budget_json"]) == budget
                and actual_inputs == expected_inputs
                and len(existing["tasks"]) == len(tasks)
            )
            if not same_request:
                raise OrchestrationError(
                    "idempotency key already used for a different workflow request"
                )
            return self._response(workflow["workflow_id"])
        return self._response(workflow["workflow_id"])

    async def run(self, workflow_id: str):
        if not self.store.get(workflow_id):
            raise KeyError(workflow_id)
        self.store.recover_expired_leases()
        snapshot = self.store.get(workflow_id)
        if snapshot["workflow"]["state"] in ("CANCELLED", "CANCEL_REQUESTED"):
            return self._response(workflow_id)
        self._recover_agent_proposal_outputs(snapshot["tasks"])
        self._recover_agent_action_outputs(snapshot["tasks"])
        snapshot = self.store.get(workflow_id)
        if snapshot["workflow"]["state"] == "RUNNING" and any(
            task["state"] == "RUNNING" for task in snapshot["tasks"]
        ):
            # Another scheduler owns active leased work. Poll; do not race it.
            return self._response(workflow_id)
        budget = json.loads(snapshot["workflow"]["budget_json"])
        if len(snapshot["tasks"]) > budget["max_tasks"]:
            self.checkpointer.checkpoint_workflow(
                workflow_id, "FAILED", {"error": "task budget exceeded"}
            )
            raise OrchestrationError("task budget exceeded")
        self.dependencies.validate_acyclic(snapshot["tasks"])
        self.checkpointer.checkpoint_workflow(workflow_id, "RUNNING")
        pending = {
            task["task_id"]: task
            for task in snapshot["tasks"]
            if task["state"] not in ("SUCCEEDED", "CANCELLED", "ABANDONED")
        }
        completed = {
            task["agent_id"]: json.loads(task["output_json"])
            for task in snapshot["tasks"]
            if task["state"] == "SUCCEEDED" and task["output_json"]
        }
        while pending:
            fresh = self.store.get(workflow_id)
            rows = {task["task_id"]: task for task in fresh["tasks"]}
            ready, blocked = self.dependencies.resolve(pending, rows)
            for task in blocked:
                self.checkpointer.checkpoint_task(
                    task["task_id"], "ABANDONED", error="dependency did not succeed"
                )
                pending.pop(task["task_id"])
            if not ready:
                if pending:
                    if any(task["state"] == "RUNNING" for task in pending.values()):
                        self.checkpointer.checkpoint_workflow(workflow_id, "WAITING")
                        return self._response(workflow_id)
                    raise OrchestrationError("dependency deadlock or unresolved dependency")
                break
            batch = self.scheduler.select_batch(ready)

            async def invoke(task, attempt, rows=rows):
                task_input = json.loads(task["input_json"])
                memory_access = task_input.pop("memory_access", None)
                memory_proposal_access = task_input.pop("memory_proposals", None)
                action_proposal_access = task_input.pop("action_proposals", None)
                if memory_access is not None:
                    # Agent identity comes from the persisted, registry-validated task row.
                    # It is never accepted from user context or worker-supplied arguments.
                    authorized_memories = self.memory_context_provider(
                        agent_id=task["agent_id"],
                        scope=memory_access["scope"],
                        query=memory_access["query"],
                        limit=memory_access["limit"],
                    )
                    task_input["authorized_memory_context"] = authorized_memories
                if memory_proposal_access is not None:
                    self.memory_proposal_authorizer(
                        agent_id=task["agent_id"],
                        scope=memory_proposal_access["scope"],
                    )
                for dep_id in json.loads(task["dependencies_json"]):
                    dependency = rows[dep_id]
                    task_input[dependency["agent_id"]] = json.loads(
                        dependency["output_json"] or "{}"
                    )
                result = await self.supervisor.execute(
                    {**task, "attempt": task["attempt"] + attempt, "input": task_input},
                    budget,
                )
                result = self.validator.validate(result)
                if memory_proposal_access is not None:
                    has_proposal_output = "memory_proposals" in result
                    raw_proposals = result.pop("memory_proposals", [])
                    if has_proposal_output:
                        proposal_ids = self.memory_proposal_persistor(
                            agent_id=task["agent_id"],
                            task_id=task["task_id"],
                            scope=memory_proposal_access["scope"],
                            proposals=raw_proposals,
                            max_proposals=memory_proposal_access["max_proposals"],
                        )
                    else:
                        proposal_ids = []
                    result["memory_proposals_submitted"] = proposal_ids
                else:
                    # An agent cannot persist proposals unless the workflow explicitly opted in.
                    result.pop("memory_proposals", None)
                if action_proposal_access is not None:
                    has_action_output = "action_proposals" in result
                    raw_actions = result.pop("action_proposals", [])
                    if has_action_output:
                        proposal_ids = self.action_proposal_persistor(
                            agent_id=task["agent_id"],
                            task_id=task["task_id"],
                            workspace_id=action_proposal_access["workspace_id"],
                            proposals=raw_actions,
                            max_proposals=action_proposal_access["max_proposals"],
                        )
                    else:
                        proposal_ids = []
                    result["action_proposals_submitted"] = proposal_ids
                else:
                    # No action-proposal payload may escape without explicit workflow opt-in.
                    result.pop("action_proposals", None)
                # The isolated worker first checkpoints its raw result. Persist the sanitized,
                # policy-processed result before the scheduler exposes it to dependent tasks.
                self.store.transition(
                    task["task_id"],
                    "SUCCEEDED",
                    output=result,
                    attempt=task["attempt"] + attempt + 1,
                )
                return result

            async def run_one(task):
                try:
                    result = await self.retries.run(task, invoke, budget["max_retries"])
                    return self.validator.validate(result)
                except (RuntimeError, ValueError) as exc:
                    current_task_state = self.store.task_state(task["task_id"])
                    if current_task_state not in ("CANCELLED", "CANCEL_REQUESTED"):
                        self.checkpointer.checkpoint_task(task["task_id"], "FAILED", error=str(exc))
                    return {"_error": str(exc)}

            outputs = await self.dispatcher.dispatch(batch, run_one)
            current_state = self.store.get(workflow_id)["workflow"]["state"]
            if current_state in ("CANCEL_REQUESTED", "CANCELLED"):
                self.checkpointer.checkpoint_workflow(workflow_id, "CANCELLED")
                return self._response(workflow_id)
            failure = None
            for task, output in zip(batch, outputs):
                pending.pop(task["task_id"])
                if "_error" in output:
                    failure = failure or {"failed_task": task["task_id"], "error": output["_error"]}
                else:
                    completed[task["agent_id"]] = output
            if failure:
                for task in pending.values():
                    self.checkpointer.checkpoint_task(
                        task["task_id"], "ABANDONED", error="workflow stopped after task failure"
                    )
                self.checkpointer.checkpoint_workflow(workflow_id, "FAILED", failure)
                raise OrchestrationError(failure["error"])
        final = {
            "goal": snapshot["workflow"]["goal"],
            "agent_outputs": completed,
            "validated": all(
                isinstance(value, dict) and bool(value) for value in completed.values()
            ),
            "task_count": len(snapshot["tasks"]),
        }
        self.checkpointer.checkpoint_workflow(workflow_id, "SUCCEEDED", final)
        return self._response(workflow_id)

    @staticmethod
    def _authorized_memory_context(*, agent_id: str, scope: str, query: str, limit: int):
        from sparkle.db.session import SessionLocal
        from sparkle.memory.grants import agent_memory_grants

        from sparkle.memory.errors import MemoryForbidden

        try:
            with SessionLocal() as db:
                memories = agent_memory_grants.read(
                    db, agent_id=agent_id, scope=scope, query=query, limit=limit
                )
                return [memory.model_dump(mode="json") for memory in memories]
        except MemoryForbidden as exc:
            # The task runner treats authorization denial as a controlled task failure.
            raise OrchestrationAuthorizationError("agent memory access denied") from exc

    def _recover_agent_proposal_outputs(self, tasks: list[dict]) -> None:
        """Finish proposal persistence/sanitization if the process died after worker checkpoint."""
        for task in tasks:
            if task["state"] != "SUCCEEDED" or not task["output_json"]:
                continue
            output = json.loads(task["output_json"])
            if "memory_proposals" not in output:
                continue
            raw_proposals = output.pop("memory_proposals")
            task_input = json.loads(task["input_json"])
            proposal_access = task_input.get("memory_proposals")
            if proposal_access is None:
                self.store.transition(task["task_id"], "SUCCEEDED", output=output)
                continue
            try:
                self.memory_proposal_authorizer(
                    agent_id=task["agent_id"],
                    scope=proposal_access["scope"],
                )
                proposal_ids = self.memory_proposal_persistor(
                    agent_id=task["agent_id"],
                    task_id=task["task_id"],
                    scope=proposal_access["scope"],
                    proposals=raw_proposals,
                    max_proposals=proposal_access["max_proposals"],
                )
                output["memory_proposals_submitted"] = proposal_ids
            except OrchestrationError:
                # The agent task succeeded, but proposal policy or consent may have changed
                # during recovery. Do not retry or expose unreviewed proposal payloads.
                output["memory_proposals_rejected"] = True
            self.store.transition(task["task_id"], "SUCCEEDED", output=output)

    def _recover_agent_action_outputs(self, tasks: list[dict]) -> None:
        """Recover idempotent Governance proposal persistence after a worker checkpoint."""
        for task in tasks:
            if task["state"] != "SUCCEEDED" or not task["output_json"]:
                continue
            output = json.loads(task["output_json"])
            if "action_proposals" not in output:
                continue
            raw_actions = output.pop("action_proposals")
            task_input = json.loads(task["input_json"])
            access = task_input.get("action_proposals")
            if access is None:
                self.store.transition(task["task_id"], "SUCCEEDED", output=output)
                continue
            try:
                ids = self.action_proposal_persistor(
                    agent_id=task["agent_id"],
                    task_id=task["task_id"],
                    workspace_id=access["workspace_id"],
                    proposals=raw_actions,
                    max_proposals=access["max_proposals"],
                )
                output["action_proposals_submitted"] = ids
            except OrchestrationError:
                output["action_proposals_rejected"] = True
            self.store.transition(task["task_id"], "SUCCEEDED", output=output)

    @staticmethod
    def _persist_agent_action_proposals(
        *, agent_id: str, task_id: str, workspace_id: str, proposals, max_proposals: int
    ):
        from pydantic import ValidationError
        from sparkle.db.session import SessionLocal
        from sparkle.governance.bootstrap import get_governance_service
        from sparkle.governance.contracts import ActionProposalCreate
        from sparkle.execution.errors import ExecutionError
        from sparkle.governance.service import GovernanceError
        from sparkle.orchestration.agents import AgentRegistry

        if not isinstance(proposals, list) or len(proposals) > max_proposals:
            raise OrchestrationPermanentError("agent action proposal output exceeded its contract")
        try:
            manifest = AgentRegistry().get(agent_id)
            candidates = []
            for index, raw in enumerate(proposals):
                if not isinstance(raw, dict) or set(raw) - {
                    "action_type",
                    "adapter",
                    "parameters",
                    "rationale_summary",
                }:
                    raise ValueError("unknown action proposal fields")
                adapter = raw.get("adapter")
                if adapter not in manifest.allowed_tools:
                    raise ValueError("adapter is not allowlisted for this agent")
                governance = get_governance_service()
                spec = governance.registry.get(adapter).spec
                candidates.append(
                    ActionProposalCreate(
                        action_type=raw["action_type"],
                        adapter=adapter,
                        parameters=raw.get("parameters", {}),
                        rationale_summary=raw.get("rationale_summary", ""),
                        expected_side_effects=[
                            f"Registered adapter effect: {spec.side_effect.value}"
                        ],
                        reversible=spec.side_effect.value not in ("destructive", "external"),
                        idempotency_key=f"agent-task:{task_id}:action:{index}",
                        workspace_id=workspace_id,
                    )
                )
            with SessionLocal() as db:
                rows = governance.submit_agent_proposals(
                    db,
                    candidates,
                    agent_id=agent_id,
                )
            return [row.proposal_id for row in rows]
        except (ValidationError, ValueError, KeyError, GovernanceError, ExecutionError) as exc:
            raise OrchestrationPermanentError(
                "agent action proposal rejected by schema or Governance policy"
            ) from exc

    @staticmethod
    def _authorize_agent_proposals(*, agent_id: str, scope: str):
        from sparkle.db.session import SessionLocal
        from sparkle.memory.errors import MemoryForbidden
        from sparkle.memory.grants import agent_memory_grants

        try:
            with SessionLocal() as db:
                return agent_memory_grants.authorize_agent_proposals(
                    db, agent_id=agent_id, scope=scope
                )
        except MemoryForbidden as exc:
            raise OrchestrationAuthorizationError(
                "agent memory proposal permission denied"
            ) from exc

    @staticmethod
    def _persist_agent_proposals(
        *, agent_id: str, task_id: str, scope: str, proposals, max_proposals: int
    ):
        from pydantic import ValidationError
        from sparkle.db.session import SessionLocal
        from sparkle.memory.errors import MemoryForbidden, MemoryStateError, MemoryValidationError
        from sparkle.memory.grants import AgentMemoryProposal, agent_memory_grants

        if not isinstance(proposals, list) or len(proposals) > max_proposals:
            raise OrchestrationPermanentError("agent memory proposal output exceeded its contract")
        try:
            candidates = [AgentMemoryProposal.model_validate(raw) for raw in proposals]
            with SessionLocal() as db:
                memories = agent_memory_grants.propose_many(
                    db,
                    agent_id=agent_id,
                    task_id=task_id,
                    scope=scope,
                    proposals=candidates,
                )
                return [memory.memory_id for memory in memories]
        except (ValidationError, MemoryForbidden, MemoryStateError, MemoryValidationError) as exc:
            raise OrchestrationPermanentError(
                "agent memory proposal rejected by policy or schema"
            ) from exc

    def get(self, workflow_id):
        return self._response(workflow_id)

    def list_workflows(self, *, limit=50, offset=0):
        workflow_ids = self.store.list_workflow_ids(limit=limit, offset=offset)
        return [self._response(workflow_id) for workflow_id in workflow_ids]

    def cancel(self, workflow_id):
        current = self._response(workflow_id)
        if current is None:
            return None
        if current["state"] in ("SUCCEEDED", "FAILED", "CANCELLED", "ABANDONED"):
            return current
        self.store.cancel(workflow_id)
        return self._response(workflow_id)

    def _response(self, workflow_id):
        snapshot = self.store.get(workflow_id)
        if not snapshot:
            return None
        workflow = snapshot["workflow"]
        return {
            "workflow_id": workflow["workflow_id"],
            "state": workflow["state"],
            "goal": workflow["goal"],
            "tasks": [
                {
                    "task_id": task["task_id"],
                    "agent_id": task["agent_id"],
                    "objective": task["objective"],
                    "state": task["state"],
                    "attempt": task["attempt"],
                    "dependencies": json.loads(task["dependencies_json"]),
                    "output": json.loads(task["output_json"]) if task["output_json"] else None,
                    "error": task["error"],
                }
                for task in snapshot["tasks"]
            ],
            "result": json.loads(workflow["result_json"]) if workflow["result_json"] else None,
            "created_at": workflow["created_at"],
            "updated_at": workflow["updated_at"],
        }

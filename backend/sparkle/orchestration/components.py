"""Explicit orchestration components used by the workflow service."""

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any

from sparkle.orchestration.agents import AgentRegistry
from sparkle.orchestration.contracts import Budget, PlannedSubtask, TaskPlan
from sparkle.orchestration.store import WorkflowStore


class AgentManifestManager:
    def __init__(self, registry: AgentRegistry | None = None):
        self.registry = registry or AgentRegistry()

    def list_manifests(self):
        return self.registry.list()

    def resolve(self, agent_id: str):
        return self.registry.get(agent_id)


class DependencyResolver:
    def resolve(self, pending: dict[str, dict], rows: dict[str, dict]):
        ready, blocked = [], []
        for task in pending.values():
            dependencies = __import__("json").loads(task["dependencies_json"])
            if any(dep not in rows for dep in dependencies):
                raise ValueError("task references an unknown dependency")
            states = [rows[dep]["state"] for dep in dependencies]
            if any(state in ("FAILED", "CANCELLED", "ABANDONED") for state in states):
                blocked.append(task)
            elif all(state == "SUCCEEDED" for state in states):
                ready.append(task)
        return ready, blocked

    def validate_acyclic(self, tasks: list[dict]):
        graph = {t["task_id"]: __import__("json").loads(t["dependencies_json"]) for t in tasks}
        visiting, visited = set(), set()

        def visit(node):
            if node in visiting:
                raise ValueError("dependency cycle detected")
            if node in visited:
                return
            visiting.add(node)
            for dep in graph[node]:
                if dep not in graph:
                    raise ValueError("unknown dependency")
                visit(dep)
            visiting.remove(node)
            visited.add(node)

        for node in graph:
            visit(node)


class TaskScheduler:
    def __init__(self, manifests: AgentManifestManager):
        self.manifests = manifests

    def select_batch(self, ready: list[dict]):
        counts = defaultdict(int)
        selected = []
        for task in ready:
            cap = self.manifests.resolve(task["agent_id"]).max_concurrency
            if counts[task["agent_id"]] < cap:
                selected.append(task)
                counts[task["agent_id"]] += 1
        return selected


class TaskDispatcher:
    async def dispatch(self, tasks: list[dict], handler: Callable[[dict], Awaitable[dict]]):
        return await asyncio.gather(*(handler(task) for task in tasks))


class ResultValidator:
    def validate(self, result: Any):
        if not isinstance(result, dict) or not result:
            raise ValueError("agent result must be a non-empty object")
        if "_error" in result:
            raise ValueError("agent result contains a reserved error field")
        return result


class RetryManager:
    async def run(
        self, task: dict, handler: Callable[[dict, int], Awaitable[dict]], max_retries: int
    ):
        last_error = None
        for attempt in range(max_retries + 1):
            try:
                return await handler(task, attempt)
            except Exception as exc:  # noqa: BLE001 - retry boundary captures handler failures
                last_error = exc
                if attempt >= max_retries or getattr(exc, "retryable", True) is False:
                    break
                await asyncio.sleep(min(0.1 * (2**attempt), 1.0))
        raise RuntimeError(str(last_error)) from last_error


class ExecutionCheckpointer:
    def __init__(self, store: WorkflowStore):
        self.store = store

    def checkpoint_workflow(self, workflow_id: str, state: str, result=None):
        self.store.workflow_state(workflow_id, state, result)

    def checkpoint_task(self, task_id: str, state: str, **kwargs):
        self.store.transition(task_id, state, **kwargs)


class TaskPlanner:
    """Policy-bounded deterministic planner; model-backed plan proposals can replace this adapter."""

    def __init__(self, manifests: AgentManifestManager):
        self.manifests = manifests

    def create_plan(self, goal: str, budget: Budget) -> TaskPlan:
        subtasks = [
            PlannedSubtask(
                id="planning",
                agent_id="planning",
                objective="Decompose the goal into bounded specialist work and dependency order",
                depth=0,
            ),
            PlannedSubtask(
                id="research",
                agent_id="research",
                objective="Gather evidence relevant to the user's goal",
                depends_on=["planning"],
                depth=1,
            ),
            PlannedSubtask(
                id="coding",
                agent_id="coding",
                objective="Review implementation implications",
                depends_on=["planning"],
                depth=1,
            ),
            PlannedSubtask(
                id="knowledge",
                agent_id="knowledge",
                objective="Structure research evidence with provenance",
                depends_on=["research"],
                depth=2,
            ),
            PlannedSubtask(
                id="rnd",
                agent_id="rnd",
                objective="Identify technical risks and research directions",
                depends_on=["planning"],
                depth=1,
            ),
            PlannedSubtask(
                id="learning",
                agent_id="learning",
                objective="Translate the goal and evidence into learning objectives",
                depends_on=["research"],
                depth=2,
            ),
            PlannedSubtask(
                id="automation",
                agent_id="automation",
                objective="Design an automation outline without scheduling side effects",
                depends_on=["planning", "coding"],
                depth=2,
            ),
            PlannedSubtask(
                id="execution",
                agent_id="execution",
                objective="Review execution constraints and Governance requirements",
                depends_on=["planning", "coding", "automation"],
                depth=2,
            ),
            PlannedSubtask(
                id="communication",
                agent_id="communication",
                objective="Prepare a concise communication summary from specialist findings",
                depends_on=["research", "knowledge", "learning", "execution", "automation"],
                depth=2,
            ),
            PlannedSubtask(
                id="personal_assistant",
                agent_id="personal_assistant",
                objective="Synthesize validated outputs from all specialist agents",
                depends_on=[
                    "planning",
                    "knowledge",
                    "coding",
                    "learning",
                    "execution",
                    "communication",
                    "rnd",
                ],
                depth=2,
            ),
        ]
        plan = TaskPlan(goal=goal, subtasks=subtasks)
        if len(plan.subtasks) > budget.max_tasks:
            raise ValueError("planner output exceeds task-count budget")
        for task in plan.subtasks:
            manifest = self.manifests.resolve(task.agent_id)
            if (
                task.depth > budget.max_delegation_depth
                or task.depth > manifest.max_delegation_depth
            ):
                raise ValueError(f"delegation depth budget exceeded for {task.agent_id}")
        return plan

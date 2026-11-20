"""Bounded agent execution loop with deterministic handlers and checkpointed retries."""

import asyncio
import time
from collections.abc import Callable
from typing import Any

from sparkle.orchestration.agents import AgentRegistry
from sparkle.orchestration.store import WorkflowStore


class AgentRuntime:
    def __init__(self, store: WorkflowStore, registry: AgentRegistry | None = None):
        self.store = store
        self.registry = registry or AgentRegistry()
        self.handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "personal_assistant": self._assistant,
            "research": self._research,
            "knowledge": self._knowledge,
            "learning": self._learning,
            "coding": self._coding,
            "planning": self._planning,
            "execution": self._execution,
            "automation": self._automation,
            "communication": self._communication,
            "rnd": self._rnd,
        }

    def register_handler(self, agent_id, handler):
        self.registry.get(agent_id)
        self.handlers[agent_id] = handler

    async def execute(self, task: dict, budget: dict):
        manifest = self.registry.get(task["agent_id"])
        if task["depth"] > manifest.max_delegation_depth:
            raise ValueError("agent delegation depth exceeded")
        handler = self.handlers.get(task["agent_id"])
        if not handler:
            raise RuntimeError("agent handler unavailable")
        start = time.monotonic()
        max_seconds = budget["max_runtime_seconds"]
        self.store.transition(task["task_id"], "RUNNING", attempt=task["attempt"])
        try:
            if task["depth"] > budget["max_delegation_depth"]:
                raise ValueError("delegation depth exceeded")
            if time.monotonic() - start > max_seconds:
                raise TimeoutError("runtime budget exceeded")
            result = await asyncio.wait_for(
                asyncio.to_thread(handler, task["input"]), timeout=max_seconds
            )
            if not isinstance(result, dict) or not result:
                raise ValueError("agent returned invalid result")
            if time.monotonic() - start > max_seconds:
                raise TimeoutError("runtime budget exceeded")
            self.store.transition(
                task["task_id"], "SUCCEEDED", output=result, attempt=task["attempt"]
            )
            return result
        except Exception as exc:
            self.store.transition(
                task["task_id"],
                "FAILED",
                error=f"{type(exc).__name__}: {exc}",
                attempt=task["attempt"],
            )
            raise

    @staticmethod
    def _assistant(i):
        return {
            "intent": i.get("goal", ""),
            "accepted": True,
            "context_keys": sorted(i.get("context", {})),
        }

    @staticmethod
    def _research(i):
        return {
            "findings": [
                {
                    "claim": "A durable orchestrator must persist task state and treat model output as untrusted.",
                    "basis": "SPARKLE architecture and governance contracts",
                }
            ],
            "limitations": ["Live external research connector not configured"],
        }

    @staticmethod
    def _knowledge(i):
        return {
            "knowledge_items": [
                {
                    "content": i.get("research", {}).get("findings", []),
                    "provenance": "research task output",
                    "verified": False,
                }
            ]
        }

    @staticmethod
    def _learning(i):
        return {
            "learning_objectives": [
                "Understand the workflow decomposition",
                "Understand dependency and retry semantics",
            ],
            "explanation": "Tasks run only after dependencies succeed.",
        }

    @staticmethod
    def _coding(i):
        return {
            "implementation_review": "Orchestration package provides registry, contracts, SQLite checkpoints, dependency gating, retries and API routes.",
            "checks": ["Strict Pydantic contracts", "Idempotent workflow submission"],
        }

    @staticmethod
    def _planning(i):
        return {
            "plan": "Research, structure knowledge, then synthesize with assistant.",
            "dependency_rule": "Each downstream task waits for all declared dependencies.",
        }

    @staticmethod
    def _execution(i):
        return {
            "execution_policy": "No side effects are performed by this workflow.",
            "governance": "All external actions require a separate Governance decision.",
        }

    @staticmethod
    def _automation(i):
        return {
            "automation_design": "Schedule workflow submission through the approved Automation module; no schedule is created here."
        }

    @staticmethod
    def _communication(i):
        return {"message": "Workflow completed. Results are checkpointed and validated."}

    @staticmethod
    def _rnd(i):
        return {
            "research_direction": "Evaluate durable queue throughput and worker isolation before introducing a broker."
        }

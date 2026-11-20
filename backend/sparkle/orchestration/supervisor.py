"""Process-isolated worker supervisor with durable leases and heartbeats."""

from __future__ import annotations

import asyncio
import multiprocessing
import time
from uuid import uuid4

from sparkle.orchestration.worker_process import execute_in_worker


class WorkerExecutionError(RuntimeError):
    pass


class WorkerSupervisor:
    def __init__(
        self,
        store,
        runtime,
        *,
        lease_seconds: int = 30,
        heartbeat_seconds: float = 1.0,
        max_workers: int = 4,
    ):
        self.store = store
        self.runtime = runtime
        self.lease_seconds = lease_seconds
        self.heartbeat_seconds = heartbeat_seconds
        self.max_workers = max_workers
        self.context = multiprocessing.get_context("fork")
        self._semaphore = asyncio.Semaphore(max_workers)

    async def execute(self, task: dict, budget: dict):
        async with self._semaphore:
            return await self._execute_one(task, budget)

    async def _execute_one(self, task: dict, budget: dict):
        owner = f"worker-{uuid4()}"
        claimed = self.store.claim_task(task["task_id"], owner, self.lease_seconds)
        if not claimed:
            raise WorkerExecutionError("task lease unavailable; another worker owns this task")
        task = {**task, "attempt": claimed["attempt"]}
        receive, send = self.context.Pipe(duplex=False)
        process = self.context.Process(
            target=execute_in_worker,
            args=(
                self.store.path,
                self.runtime.handlers,
                self.runtime.registry,
                task,
                budget,
                send,
            ),
            name=f"sparkle-agent-{task['agent_id']}",
            daemon=True,
        )
        started = time.monotonic()
        try:
            process.start()
            send.close()
            while process.is_alive():
                await asyncio.sleep(self.heartbeat_seconds)
                process.join(timeout=0)
                if process.is_alive():
                    self.store.heartbeat_task(task["task_id"], owner, self.lease_seconds)
                    if self.store.task_state(task["task_id"]) == "CANCEL_REQUESTED":
                        process.terminate()
                        process.join(timeout=2)
                        self.store.transition(
                            task["task_id"], "CANCELLED", error="worker cancelled"
                        )
                        raise WorkerExecutionError("task cancellation requested")
                if time.monotonic() - started > budget["max_runtime_seconds"]:
                    process.terminate()
                    process.join(timeout=2)
                    self.store.fail_lease(task["task_id"], owner, "worker runtime budget exceeded")
                    raise WorkerExecutionError("worker runtime budget exceeded")
            process.join()
            if not receive.poll(1):
                self.store.fail_lease(
                    task["task_id"],
                    owner,
                    f"worker exited without result (exit={process.exitcode})",
                )
                raise WorkerExecutionError(
                    f"worker exited without result (exit={process.exitcode})"
                )
            payload = receive.recv()
            if not payload["ok"]:
                raise WorkerExecutionError(payload["error"])
            self.store.release_lease(task["task_id"], owner)
            return payload["result"]
        except BaseException:
            if process.is_alive():
                process.terminate()
                process.join(timeout=2)
            # Do not clear a RUNNING task's lease on supervisor cancellation or
            # unexpected failure. The durable lease must expire so recovery can
            # safely requeue it; clearing it here strands the task in RUNNING.
            raise
        finally:
            receive.close()

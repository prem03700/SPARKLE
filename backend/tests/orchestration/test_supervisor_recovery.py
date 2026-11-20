import asyncio

import pytest

from sparkle.orchestration.supervisor import WorkerExecutionError, WorkerSupervisor


class FakeStore:
    def __init__(self):
        self.released = []
        self.failed = []

    def claim_task(self, task_id, owner, lease_seconds):
        return {"attempt": 1}

    def release_lease(self, task_id, owner):
        self.released.append((task_id, owner))

    def fail_lease(self, task_id, owner, error):
        self.failed.append((task_id, owner, error))


@pytest.mark.parametrize("failure", [RuntimeError("supervisor cancelled"), WorkerExecutionError("worker failed")])
def test_failed_execution_does_not_clear_durable_lease(failure):
    store = FakeStore()
    supervisor = WorkerSupervisor(store, runtime=None)

    async def execute_one(_task, _budget):
        # Exercise the exception cleanup invariant directly. A real process crash
        # leaves the persisted lease in place for recover_expired_leases().
        raise failure

    supervisor._execute_one = execute_one
    with pytest.raises(type(failure)):
        asyncio.run(supervisor.execute({"task_id": "task-1"}, {}))
    assert store.released == []

"""Child-process entrypoint; rebuilds process-local DB locks after fork."""

from __future__ import annotations

import traceback


def execute_in_worker(db_path, handlers, registry, task, budget, result_connection):
    try:
        import asyncio

        from sparkle.orchestration.runtime import AgentRuntime
        from sparkle.orchestration.store import WorkflowStore

        store = WorkflowStore(db_path)
        runtime = AgentRuntime(store, registry)
        runtime.handlers = handlers
        result = asyncio.run(runtime.execute(task, budget))
        result_connection.send({"ok": True, "result": result})
    except Exception as exc:  # noqa: BLE001 - report child failures to supervisor
        result_connection.send(
            {
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(limit=12),
            }
        )
    finally:
        result_connection.close()

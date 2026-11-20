"""Process manager: spawn, monitor, bound, cancel and reap child processes.

Every child is started with an explicit argv list (never a shell), an explicit environment,
no stdin by default, and in its own session. While running, a monitor samples the child's whole
process tree via /proc and kills it if it exceeds the memory or process-count limits. Timeouts,
cancellation (asyncio.CancelledError) and output floods all end in the same tree-wide kill, so no
descendant survives the call.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import time
from dataclasses import dataclass, field
from uuid import UUID

_PAGE = os.sysconf("SC_PAGE_SIZE")


@dataclass
class ProcessOutcome:
    returncode: int | None
    stdout: bytes
    stderr: bytes
    truncated: bool
    reason: str | None  # None | timeout | cancelled | memory | processes | output_limit
    duration_ms: int
    peak_rss_bytes: int
    peak_processes: int


@dataclass
class _Active:
    pid: int
    argv0: str
    started: float
    reason: str | None = None
    peak_rss: int = 0
    peak_procs: int = 0
    proc: asyncio.subprocess.Process | None = field(default=None, repr=False)


def _ppid_map() -> dict[int, int]:
    """pid -> parent pid for every visible process."""
    table: dict[int, int] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", "rb") as handle:
                raw = handle.read().decode("utf-8", "replace")
            # comm may contain spaces/parentheses: split after the *last* ')'
            fields = raw.rsplit(")", 1)[1].split()
            table[int(entry)] = int(fields[1])
        except (OSError, IndexError, ValueError):
            continue
    return table


def descendants(root: int, table: dict[int, int] | None = None) -> set[int]:
    table = table if table is not None else _ppid_map()
    children: dict[int, list[int]] = {}
    for pid, parent in table.items():
        children.setdefault(parent, []).append(pid)
    found, frontier = set(), [root]
    while frontier:
        for child in children.get(frontier.pop(), []):
            if child not in found:
                found.add(child)
                frontier.append(child)
    return found


def _rss(pid: int) -> int:
    try:
        with open(f"/proc/{pid}/statm", "rb") as handle:
            return int(handle.read().split()[1]) * _PAGE
    except (OSError, IndexError, ValueError):
        return 0


def kill_tree(root: int) -> None:
    """SIGKILL a process and every descendant, sweeping until none remain."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.kill(root, signal.SIGKILL)
    for _ in range(5):
        victims = descendants(root)
        if not victims:
            return
        for pid in victims:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGKILL)
        time.sleep(0.01)


class ProcessManager:
    def __init__(self, *, poll_interval: float = 0.05):
        self._poll = poll_interval
        self._active: dict[UUID, _Active] = {}

    def active(self) -> list[dict[str, object]]:
        return [
            {
                "execution_id": str(eid),
                "pid": a.pid,
                "argv0": a.argv0,
                "running_ms": int((time.monotonic() - a.started) * 1000),
            }
            for eid, a in self._active.items()
        ]

    def kill(self, execution_id: UUID, reason: str = "cancelled") -> bool:
        """Immediately kill a running execution's process tree. Safe to call from any task."""
        active = self._active.get(execution_id)
        if active is None:
            return False
        active.reason = active.reason or reason
        if active.proc is not None and active.proc.returncode is None:
            kill_tree(active.pid)
        return True

    def terminate_all(self) -> int:
        count = 0
        for execution_id in list(self._active):
            count += int(self.kill(execution_id, "shutdown"))
        return count

    async def run(
        self,
        execution_id: UUID,
        argv: list[str],
        *,
        env: dict[str, str],
        timeout_seconds: float,
        max_output_bytes: int,
        max_memory_bytes: int,
        max_processes: int,
        cwd: str | None = None,
        stdin: bytes | None = None,
    ) -> ProcessOutcome:
        if not argv or not all(isinstance(a, str) for a in argv):
            raise ValueError("argv must be a non-empty list of strings")
        started = time.monotonic()
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=cwd,
            start_new_session=True,
            close_fds=True,
        )
        active = _Active(proc.pid, os.path.basename(argv[0]), started, proc=proc)
        self._active[execution_id] = active
        buffers = {"out": bytearray(), "err": bytearray()}
        flags = {"truncated": False}
        discard_limit = max_output_bytes * 16

        async def drain(stream: asyncio.StreamReader | None, key: str) -> None:
            if stream is None:
                return
            discarded = 0
            while chunk := await stream.read(65536):
                room = max_output_bytes - len(buffers[key])
                if room > 0:
                    buffers[key].extend(chunk[:room])
                if len(chunk) > room:
                    flags["truncated"] = True
                    discarded += len(chunk) - max(room, 0)
                    if discarded > discard_limit:
                        active.reason = active.reason or "output_limit"
                        kill_tree(active.pid)
                        return

        async def monitor() -> None:
            while True:
                await asyncio.sleep(self._poll)
                table = _ppid_map()
                tree = descendants(active.pid, table) | {active.pid}
                rss = sum(_rss(p) for p in tree)
                active.peak_rss = max(active.peak_rss, rss)
                active.peak_procs = max(active.peak_procs, len(tree))
                if rss > max_memory_bytes * 1.25:
                    active.reason = active.reason or "memory"
                elif len(tree) > max_processes:
                    active.reason = active.reason or "processes"
                else:
                    continue
                kill_tree(active.pid)
                return

        async def feed() -> None:
            if stdin is not None and proc.stdin is not None:
                with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                    proc.stdin.write(stdin)
                    await proc.stdin.drain()
                    proc.stdin.close()

        monitor_task = asyncio.create_task(monitor())
        try:
            async with asyncio.timeout(timeout_seconds):
                await asyncio.gather(
                    feed(), drain(proc.stdout, "out"), drain(proc.stderr, "err"), proc.wait()
                )
        except TimeoutError:
            active.reason = active.reason or "timeout"
        except asyncio.CancelledError:
            active.reason = active.reason or "cancelled"
            raise
        finally:
            monitor_task.cancel()
            if proc.returncode is None:  # still alive: timeout/cancel/limit -> kill whole tree
                kill_tree(active.pid)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), timeout=2)
            self._active.pop(execution_id, None)

        return ProcessOutcome(
            returncode=proc.returncode,
            stdout=bytes(buffers["out"]),
            stderr=bytes(buffers["err"]),
            truncated=flags["truncated"],
            reason=active.reason,
            duration_ms=int((time.monotonic() - started) * 1000),
            peak_rss_bytes=active.peak_rss,
            peak_processes=active.peak_procs,
        )

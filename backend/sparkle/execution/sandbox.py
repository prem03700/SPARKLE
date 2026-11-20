"""Isolated code execution using bubblewrap (Linux user/pid/net/ipc/uts namespaces).

What the sandboxed program gets
-------------------------------
* No network (empty network namespace), no IPC/UTS sharing, its own PID namespace, no capabilities.
* A read-only view of the system runtime (/usr) and nothing else of the host: no home directory,
  no /etc, no /var, no /run, no user data. The host filesystem is simply not mounted.
* One writable, size-capped tmpfs at /tmp. Everything in it vanishes when the run ends.
* Optionally a read-only *snapshot* of the approved workspace at /workspace (secrets and `.git`
  filtered out, symlinks dropped) - never a bind of the real directory.
* A cleared environment (no host variables, tokens or paths leak in).
* Hard rlimits (CPU, address space, file size, open files, no core dumps) applied by a trusted
  bootstrap, plus tree-wide memory/process monitoring and a wall-clock timeout by ProcessManager.

Fail-closed: if bubblewrap is missing or user namespaces are disabled the sandbox reports itself
unavailable. There is deliberately NO unsandboxed fallback.

Known gaps (see docs): no seccomp syscall filter is installed (needs libseccomp BPF generation),
no cgroup CPU/memory accounting, so a fork bomb is bounded by the process-count monitor rather
than the kernel. Both are tracked as hardening follow-ups.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Protocol
from uuid import UUID

from sparkle.execution.contracts import ResourceLimits
from sparkle.execution.errors import SandboxUnavailable, ValidationFailed
from sparkle.execution.process_manager import ProcessManager
from sparkle.execution.workspace import Workspace

MAX_CODE_BYTES = 262_144
MAX_STDIN_BYTES = 1_048_576
_RUNNER = Path(__file__).with_name("_sandbox_runner.py")


@dataclass(frozen=True)
class SandboxRequest:
    code: str
    stdin: str | None
    timeout_seconds: float
    limits: ResourceLimits
    workspace: Workspace | None = None


@dataclass(frozen=True)
class SandboxResult:
    exit_code: int | None
    stdout: str
    stderr: str
    truncated: bool
    timed_out: bool
    killed_reason: str | None
    duration_ms: int
    peak_memory_mb: float
    peak_processes: int


class Sandbox(Protocol):
    async def run_python(self, execution_id: UUID, request: SandboxRequest) -> SandboxResult: ...


class UnavailableSandbox:
    """Used when no isolation backend exists. Always refuses."""

    def __init__(self, reason: str = "no sandbox backend is available"):
        self.reason = reason

    async def run_python(self, execution_id: UUID, request: SandboxRequest) -> SandboxResult:
        raise SandboxUnavailable(self.reason)


class BubblewrapSandbox:
    _probe_cache: ClassVar[dict[str, tuple[bool, str]]] = {}

    def __init__(
        self,
        processes: ProcessManager,
        *,
        bwrap: str | None = None,
        python: str = "/usr/bin/python3",
    ):
        self._processes = processes
        self._bwrap = bwrap or shutil.which("bwrap") or "bwrap"
        self._python = python

    # ------------------------------------------------------------------ construction
    def build_command(
        self,
        *,
        code_path: Path,
        snapshot_path: Path | None,
        limits: ResourceLimits,
        probe: bool = False,
    ) -> list[str]:
        """Pure function: the exact argv that will run. Unit-tested for isolation flags."""
        cmd = [
            self._bwrap,
            "--unshare-all",  # user, ipc, pid, net, uts, cgroup: network stays *unshared*
            "--die-with-parent",
            "--new-session",
            "--cap-drop",
            "ALL",
            "--clearenv",
            "--setenv",
            "PATH",
            "/usr/bin:/bin",
            "--setenv",
            "HOME",
            "/tmp",
            "--setenv",
            "TMPDIR",
            "/tmp",
            "--setenv",
            "LANG",
            "C.UTF-8",
            "--setenv",
            "PYTHONDONTWRITEBYTECODE",
            "1",
            "--setenv",
            "PYTHONUNBUFFERED",
            "1",
            "--hostname",
            "sparkle-sandbox",
            "--ro-bind",
            "/usr",
            "/usr",
            "--symlink",
            "usr/bin",
            "/bin",
            "--symlink",
            "usr/lib",
            "/lib",
        ]
        if Path("/usr/lib64").exists():
            cmd += ["--symlink", "usr/lib64", "/lib64"]
        cmd += [
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--size",
            str(limits.scratch_mb * 1024 * 1024),
            "--tmpfs",
            "/tmp",
        ]
        if probe:
            return cmd + ["--", self._python, "-I", "-c", "pass"]
        cmd += ["--ro-bind", str(_RUNNER), "/sandbox/runner.py"]
        cmd += ["--ro-bind", str(code_path), "/sandbox/main.py"]
        if snapshot_path is not None:
            cmd += ["--ro-bind", str(snapshot_path), "/workspace"]
        cfg = json.dumps(
            {
                "cpu_seconds": limits.max_cpu_seconds,
                "memory_bytes": limits.max_memory_mb * 1024 * 1024,
                "file_bytes": limits.max_file_bytes,
                "open_files": limits.max_open_files,
            }
        )
        return cmd + ["--chdir", "/tmp", "--", self._python, "-I", "/sandbox/runner.py", cfg]

    def available(self) -> tuple[bool, str]:
        cached = self._probe_cache.get(self._bwrap)
        if cached is not None:
            return cached
        if shutil.which(self._bwrap) is None:
            result = (False, "bubblewrap (bwrap) is not installed")
        else:
            try:
                done = subprocess.run(
                    self.build_command(
                        code_path=Path("/dev/null"),
                        snapshot_path=None,
                        limits=ResourceLimits(),
                        probe=True,
                    ),
                    capture_output=True,
                    timeout=15,
                    check=False,
                    env={"PATH": "/usr/bin:/bin"},
                    stdin=subprocess.DEVNULL,
                )
                ok = done.returncode == 0
                result = (ok, "ok" if ok else "user namespaces or bubblewrap options unavailable")
            except (OSError, subprocess.SubprocessError):
                result = (False, "sandbox probe failed to run")
        self._probe_cache[self._bwrap] = result
        return result

    # ------------------------------------------------------------------ execution
    async def run_python(self, execution_id: UUID, request: SandboxRequest) -> SandboxResult:
        ok, detail = self.available()
        if not ok:
            raise SandboxUnavailable(detail)
        code = request.code.encode("utf-8")
        stdin = request.stdin.encode("utf-8") if request.stdin is not None else None
        if len(code) > MAX_CODE_BYTES or (stdin is not None and len(stdin) > MAX_STDIN_BYTES):
            raise ValidationFailed("code or stdin exceeds the allowed size")

        workdir = Path(tempfile.mkdtemp(prefix="sparkle-sbx-"))
        try:
            workdir.chmod(0o700)
            code_path = workdir / "main.py"
            code_path.write_bytes(code)
            code_path.chmod(0o400)
            snapshot: Path | None = None
            if request.workspace is not None:
                snapshot = workdir / "workspace"
                snapshot.mkdir()
                await asyncio.to_thread(request.workspace.snapshot_to, snapshot)
            argv = self.build_command(
                code_path=code_path, snapshot_path=snapshot, limits=request.limits
            )
            limits = request.limits
            outcome = await self._processes.run(
                execution_id,
                argv,
                env={"PATH": "/usr/bin:/bin"},  # for bwrap itself; the sandbox env is cleared
                timeout_seconds=request.timeout_seconds,
                max_output_bytes=limits.max_output_bytes,
                max_memory_bytes=limits.max_memory_mb * 1024 * 1024,
                max_processes=limits.max_processes,
                stdin=stdin,
            )
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

        return SandboxResult(
            exit_code=outcome.returncode,
            stdout=outcome.stdout.decode("utf-8", errors="replace"),
            stderr=outcome.stderr.decode("utf-8", errors="replace"),
            truncated=outcome.truncated,
            timed_out=outcome.reason == "timeout",
            killed_reason=outcome.reason,
            duration_ms=outcome.duration_ms,
            peak_memory_mb=round(outcome.peak_rss_bytes / (1024 * 1024), 1),
            peak_processes=outcome.peak_processes,
        )

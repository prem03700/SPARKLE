"""Trusted bootstrap executed *inside* the sandbox as PID 2, before untrusted code runs.

It lowers resource limits (hard limits, so user code cannot raise them), then executes the
untrusted program. It is bind-mounted read-only; user code cannot modify it.
"""

import json
import resource
import runpy
import sys


def _limit(kind: int, value: int) -> None:
    resource.setrlimit(kind, (value, value))


def main() -> None:
    cfg = json.loads(sys.argv[1])
    _limit(resource.RLIMIT_CORE, 0)
    _limit(resource.RLIMIT_CPU, cfg["cpu_seconds"])
    _limit(resource.RLIMIT_AS, cfg["memory_bytes"])
    _limit(resource.RLIMIT_FSIZE, cfg["file_bytes"])
    _limit(resource.RLIMIT_NOFILE, cfg["open_files"])
    sys.argv = ["main.py"]
    runpy.run_path("/sandbox/main.py", run_name="__main__")


if __name__ == "__main__":
    main()

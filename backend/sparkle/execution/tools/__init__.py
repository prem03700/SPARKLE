"""Built-in tool adapters. Each module exposes `register(registry)`."""

from sparkle.execution.registry import ToolRegistry
from sparkle.execution.tools import code, filesystem, local_info


def register_default_tools(registry: ToolRegistry) -> None:
    filesystem.register(registry)
    code.register(registry)
    local_info.register(registry)

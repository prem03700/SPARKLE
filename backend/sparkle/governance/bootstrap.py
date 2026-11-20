"""Governance composition root: one default-deny registry shared with execution."""
from functools import lru_cache

from sparkle.db.session import SessionLocal
from sparkle.execution.registry import ToolRegistry
from sparkle.execution.tools import register_default_tools
from sparkle.governance.service import GovernanceService
from sparkle.orchestration.agents import AgentRegistry


@lru_cache(maxsize=1)
def build_tool_registry() -> ToolRegistry:
    registry = ToolRegistry()
    register_default_tools(registry)
    return registry


@lru_cache(maxsize=1)
def get_governance_service() -> GovernanceService:
    return GovernanceService(SessionLocal, build_tool_registry(), AgentRegistry())

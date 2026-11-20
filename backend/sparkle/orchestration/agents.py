"""Agent manifests and capability registry. Permissions are provisioned externally, never by agents."""

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class AgentManifest:
    id: str
    name: str
    version: str
    description: str
    capabilities: tuple[str, ...]
    max_concurrency: int = 2
    max_delegation_depth: int = 2
    allowed_tools: tuple[str, ...] = ()
    requires_governance: bool = True


MANIFESTS = (
    AgentManifest(
        "personal_assistant",
        "Personal Assistant Agent",
        "1.0.0",
        "User-intent intake and synthesis",
        ("intake", "synthesis"),
    ),
    AgentManifest(
        "research",
        "Research Agent",
        "1.0.0",
        "Evidence gathering and source assessment",
        ("research", "source_analysis"),
    ),
    AgentManifest(
        "knowledge",
        "Knowledge Agent",
        "1.0.0",
        "Knowledge structuring and provenance",
        ("knowledge", "classification"),
    ),
    AgentManifest(
        "learning",
        "Learning Agent",
        "1.0.0",
        "Curricula and learning explanations",
        ("learning", "instruction"),
    ),
    AgentManifest(
        "coding",
        "Coding Agent",
        "1.0.0",
        "Code analysis and implementation planning",
        ("coding", "review"),
    ),
    AgentManifest(
        "planning",
        "Planning Agent",
        "1.0.0",
        "Task decomposition and dependency planning",
        ("planning", "delegation"),
    ),
    AgentManifest(
        "execution",
        "Execution Agent",
        "1.0.0",
        "Governed execution coordination",
        ("execution", "validation"),
    ),
    AgentManifest(
        "automation",
        "Automation Agent",
        "1.0.0",
        "Trigger and workflow design",
        ("automation", "scheduling"),
    ),
    AgentManifest(
        "communication",
        "Communication Agent",
        "1.0.0",
        "Structured communication drafts",
        ("communication", "summarization"),
    ),
    AgentManifest(
        "rnd",
        "R&D Agent",
        "1.0.0",
        "Technical exploration and prototyping",
        ("experimentation", "analysis"),
    ),
)


class AgentRegistry:
    def __init__(self, manifests=MANIFESTS):
        self._items = {m.id: m for m in manifests}
        if len(self._items) != len(manifests):
            raise ValueError("duplicate agent id")

    def get(self, agent_id: str) -> AgentManifest:
        try:
            return self._items[agent_id]
        except KeyError as exc:
            raise ValueError(f"unknown agent: {agent_id}") from exc

    def list(self):
        return [asdict(x) for x in self._items.values()]

    def supports(self, agent_id: str, capability: str) -> bool:
        return capability in self.get(agent_id).capabilities

"""Context Manager: budget the prompt against the model's working window.

Token counts are HEURISTIC ESTIMATES (no model tokenizer available provider-agnostically).
The estimator is deliberately conservative (over-counts) and the budget keeps a safety margin.
Truncation is never silent: it is reported in `ContextReport`, and the final message is never cut.
"""

from __future__ import annotations

from enum import StrEnum

from sparkle.intelligence.contracts import ContextReport, ErrorCode, Message, Role

CHARS_PER_TOKEN = 3.0  # conservative for English/code; CJK/emoji are worse
PER_MESSAGE_OVERHEAD = 8
IMAGE_TOKENS = 768
SAFETY_MARGIN = 0.05


class ContextPolicy(StrEnum):
    ERROR = "error"
    TRUNCATE_OLDEST = "truncate_oldest"


class ContextOverflowError(Exception):
    code = ErrorCode.CONTEXT_OVERFLOW

    def __init__(self, report: ContextReport) -> None:
        self.report = report
        super().__init__(
            f"prompt needs ~{report.estimated_prompt_tokens} tokens; budget is "
            f"{report.window - report.reserved_output}"
        )


def estimate_tokens(message: Message) -> int:
    return (
        int(len(message.content) / CHARS_PER_TOKEN)
        + PER_MESSAGE_OVERHEAD
        + IMAGE_TOKENS * len(message.images)
    )


class ContextManager:
    def fit(
        self,
        messages: list[Message],
        window: int,
        reserved_output: int,
        policy: ContextPolicy = ContextPolicy.ERROR,
    ) -> tuple[list[Message], ContextReport]:
        budget = int((window - reserved_output) * (1 - SAFETY_MARGIN))
        kept = list(messages)
        total = sum(estimate_tokens(m) for m in kept)

        def report(truncated: bool, dropped: int) -> ContextReport:
            return ContextReport(
                window=window,
                reserved_output=reserved_output,
                estimated_prompt_tokens=total,
                truncated=truncated,
                dropped_messages=dropped,
            )

        if total <= budget:
            return kept, report(False, 0)
        if policy is ContextPolicy.ERROR:
            raise ContextOverflowError(report(False, 0))

        dropped = 0
        # Drop oldest droppable (non-system, not the final) messages first.
        while total > budget:
            idx = next((i for i, m in enumerate(kept[:-1]) if m.role is not Role.SYSTEM), None)
            if idx is None:
                raise ContextOverflowError(report(dropped > 0, dropped))
            total -= estimate_tokens(kept.pop(idx))
            dropped += 1
        return kept, report(True, dropped)

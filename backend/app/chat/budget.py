"""The token budget of one answer: every model call it makes (router, answer, retries), input + output, in the PROVIDER's tokens.

Prompts are measured with tiktoken; Claude counts ~1.7x more tokens for the same text, so estimates are scaled by
`token_estimate_factor`. The answer prompt is fitted to what is left after a reserve for the output, and the output is capped to the rest."""
import math

from app.llm.llm_client import OUTPUT_CAP
from app.rag.tokens import count_tokens

__all__ = ["OUTPUT_CAP", "TurnBudget"]

_MIN_OUT = 120


class TurnBudget:
    def __init__(self, s, spent: int = 0) -> None:
        self.total = s.turn_token_budget
        self.reserve = s.answer_reserve_tokens
        self.max_out = s.answer_max_tokens
        self.f = s.token_estimate_factor
        self.spent = spent

    @property
    def on(self) -> bool:
        return self.total > 0

    def est(self, msgs: list[dict[str, str]]) -> int:
        """Provider tokens a prompt will be billed (estimate, rounded up)."""
        return math.ceil(sum(count_tokens(m["content"]) + 4 for m in msgs) * self.f)

    def fits(self, msgs: list[dict[str, str]]) -> bool:
        return not self.on or self.spent + self.est(msgs) + self.reserve <= self.total

    def input_room(self) -> int:
        """Prompt room left, in tiktoken tokens (for builders that count with tiktoken)."""
        return max(0, int((self.total - self.spent - self.reserve) / self.f))

    def cap(self, msgs: list[dict[str, str]]) -> int:
        """Output tokens this call may use."""
        if not self.on:
            return self.max_out
        return max(_MIN_OUT, min(self.max_out, self.total - self.spent - self.est(msgs)))

    def can_retry(self, msgs: list[dict[str, str]]) -> bool:
        """A second call fits only if its prompt plus a short answer still fits."""
        return not self.on or self.spent + self.est(msgs) + _MIN_OUT <= self.total

    def charge(self, fin) -> None:
        if fin is not None:
            self.spent += fin.input_tokens + fin.output_tokens

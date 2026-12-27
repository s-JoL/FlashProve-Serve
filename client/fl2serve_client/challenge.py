"""Which requests to audit, chosen by the client after it holds their receipts, so that no provider can know in advance."""

from __future__ import annotations

import math
import random
from collections.abc import Mapping
from dataclasses import dataclass

MOST, LEAST = 0.05, 0.01


@dataclass(frozen=True)
class Plan:
    """Request i is drawn alone, with probability min(1, scale x tokens), where scale spends `rate` of all tokens on average."""

    tokens: dict[str, int]
    rate: float
    scale: float
    chosen: tuple[str, ...]

    def probability(self, req_id: str) -> float:
        return min(1.0, self.scale * self.tokens[req_id])

    @property
    def expected_tokens(self) -> float:
        return sum(self.probability(x) * n for x, n in self.tokens.items())

    def detection(self, cheated: float) -> float:
        """A lower bound on the chance that at least one bad request is drawn, if bad ones hold this share of all tokens.

        It holds however the provider spreads them, as 1 - p <= exp(-p). It counts a draw as detection, so it is about
        cheats that an audit always catches, such as false counts, and not about subtle changes of the model.
        """
        if not 0 <= cheated <= 1:
            raise ValueError("the share must lie between 0 and 1")
        return 1 - math.exp(-self.scale * cheated * sum(self.tokens.values()))


def choose(tokens: Mapping[str, int], rate: float, source: random.Random | None = None) -> Plan:
    """`tokens` gives each request's total. The draw uses the system's randomness unless a test hands over its own."""
    if not LEAST <= rate <= MOST:
        raise ValueError("the rate must lie between 1% and 5%")
    if not tokens or min(tokens.values()) < 1:
        raise ValueError("there must be requests, each with tokens")
    source, scale = source or random.SystemRandom(), _scale(list(tokens.values()), rate)
    chosen = tuple(x for x, n in tokens.items() if source.random() < scale * n)
    return Plan(dict(tokens), rate, scale, chosen)


def _scale(sizes: list[int], rate: float) -> float:
    """The scale at which the expected audited tokens are rate x all. Capping large requests at 1 leaves more for the rest."""
    budget, rest = rate * sum(sizes), sorted(sizes, reverse=True)
    while rest:
        scale = budget / sum(size * size for size in rest)
        if scale * rest[0] <= 1:
            return scale
        budget -= rest.pop(0)
    raise AssertionError("unreachable: the budget is under the sum of all sizes")

"""How often a rule with no edge would do this well: the luck figure used in docs/RESEARCH.md and the lab."""

from __future__ import annotations

import random
import statistics


def luck(curve: list[float], block: int = 20, runs: int = 5000) -> float:
    """Chance that a rule with no edge does this well: resample 20-day blocks with the average gain removed."""
    moves = [b / a - 1 for a, b in zip(curve, curve[1:]) if a > 0]
    if len(moves) < 2:
        return 1.0
    mean, n = statistics.fmean(moves), len(moves)
    sums = [sum(moves[(i + k) % n] - mean for k in range(block)) for i in range(n)]
    rng = random.Random(7)
    blocks = max(1, n // block)
    return sum(sum(rng.choices(sums, k=blocks)) / (blocks * block) >= mean for _ in range(runs)) / runs


def best_of(p: float, tries: int) -> float:
    """The same chance when the best of ``tries`` settings was kept: at least one of them would do this well."""
    return 1 - (1 - p) ** max(1, tries)

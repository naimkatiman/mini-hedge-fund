#!/usr/bin/env python3
"""Test the strategy hunter itself, on made-up prices where the right answer is known. No network.

    python scripts/hunt_selftest.py            300 ideas on each kind of prices (about two minutes)
    python scripts/hunt_selftest.py --ideas 50

1. Random prices: every day's move is a coin toss, so no rule has an edge. Any survivor is a false
   alarm, and the test fails if there is one.
2. Planted trends: the same, plus a hidden drift of 0.3% a day that flips direction about every 60
   days. Trend and breakout rules have a real edge here, and the test fails if none survives.

Both use the hunter's own code, bars, fees (0.26%) and slippage (0.05%).
"""

from __future__ import annotations

import argparse
import math
import random
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hedgefund import hunt  # noqa: E402
from hedgefund.config import SLIPPAGE, TAKER_FEE  # noqa: E402
from hedgefund.market import DAY, Candle  # noqa: E402

NOW = hunt.CUT + 4 * 365 * DAY  # four years of held-back prices, as on the real run


def prices(seed: int, drift: float, vol: float = 0.03, mean_days: int = 60) -> dict[str, list[Candle]]:
    out = {}
    for index, symbol in enumerate(hunt.PAIRS):
        rng, price, rows, move = random.Random(seed + index), 100.0, [], drift
        for day in range((NOW - hunt.DATA_START) // DAY):
            if rng.random() < 1 / mean_days:
                move = -move
            before = price
            price *= math.exp(rng.gauss(move - 0.5 * vol * vol, vol))
            rows.append(Candle(hunt.DATA_START + day * DAY, before, max(before, price) * 1.01,
                               min(before, price) * 0.99, price, 1.0))
        out[symbol] = rows
    return out


def run(name: str, candles: dict, ideas: int) -> dict:
    with tempfile.TemporaryDirectory() as folder:
        summary = hunt.run_hunt(Path(folder), TAKER_FEE, SLIPPAGE, budget=ideas, out=lambda *_: None,
                                prices=lambda: candles, clock=lambda: NOW)
    best = summary["best_held_back"]
    print(f"{name}: tried {summary['tried']}, judged on held-back prices {summary['looks']}, "
          f"survived {summary['survived']}" + (f". Best held-back Sharpe {best['sharpe']:.2f}" if best else ""))
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ideas", type=int, default=300)
    args = parser.parse_args()
    noise = run("Random prices (no edge)", prices(1, 0.0), args.ideas)
    planted = run("Planted trends (a real edge)", prices(11, 0.003), args.ideas)
    ok = noise["survived"] == 0 and planted["survived"] > 0
    print("PASS: no false alarm, and the planted edge was found." if ok else
          "FAIL: " + ("a rule survived on random prices. " if noise["survived"] else "") +
          ("the planted edge was missed." if not planted["survived"] else ""))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

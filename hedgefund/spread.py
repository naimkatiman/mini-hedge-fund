"""The bid-ask spread measured on each price check, set against the slippage the fund charges.

The fund charges a fixed slippage on every fill. Kraken's ticker also gives the best bid and ask, so
each check records half the gap between them, which is what an order crossing the spread would pay.
Over many checks this shows whether the fixed charge is on the safe side or too kind to the robots.
"""

from __future__ import annotations

import math
from collections import deque
from typing import Iterable

KEEP = 500  # checks kept per market, newest last
MIN_CHECKS = 3  # fewer than this and the verdict is "too early"


def half_spread_pct(bid: float | None, ask: float | None) -> float | None:
    """Half of the bid-ask gap as a percent of the mid price; None for a missing or crossed quote."""
    if bid is None or ask is None or bid <= 0 or ask < bid:
        return None
    mid = (bid + ask) / 2
    return (ask - bid) / 2 / mid * 100


def _quantile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    at = q * (len(ordered) - 1)
    low = int(at)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (at - low)


class SpreadLog:
    """Recent half-spreads per market. Saved with the fund, so restarts and one-check runs add up."""

    def __init__(self, saved: dict[str, list[float]] | None = None):
        self._rows: dict[str, deque] = {}
        for symbol, values in (saved.items() if isinstance(saved, dict) else ()):
            if not isinstance(values, list):
                continue
            clean = [float(v) for v in values
                     if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0]
            if clean:
                self._rows[symbol] = deque(clean[-KEEP:], maxlen=KEEP)

    def add(self, symbol: str, bid: float | None, ask: float | None) -> bool:
        half = half_spread_pct(bid, ask)
        if half is None:
            return False
        self._rows.setdefault(symbol, deque(maxlen=KEEP)).append(round(half, 6))
        return True

    def to_dict(self, symbols: Iterable[str] | None = None) -> dict[str, list[float]]:
        """The saved form; with ``symbols``, only those markets (the fund's own)."""
        keep = None if symbols is None else set(symbols)
        return {symbol: list(values) for symbol, values in self._rows.items() if keep is None or symbol in keep}

    def state(self, slippage: float, symbols: Iterable[str]) -> dict | None:
        """Measured half-spread per market against the charged slippage (a fraction, e.g. 0.0005).

        verdict: "too_early" while any measured market has fewer than MIN_CHECKS checks, then
        "covered" when every market's median is at or below the charge, else "higher" (results may
        be too kind). It covers the quoted top-of-book spread at check times only, not depth.
        None when no check had a bid and ask (demo prices, or a feed without them).
        """
        charged = slippage * 100
        markets = []
        for symbol in symbols:
            values = list(self._rows.get(symbol, ()))
            if not values:
                continue
            markets.append({"symbol": symbol, "checks": len(values),
                            "median_pct": round(_quantile(values, 0.5), 4),
                            "high_pct": round(_quantile(values, 0.9), 4)})
        if not markets:
            return None
        ready = all(m["checks"] >= MIN_CHECKS for m in markets)
        worst = max(markets, key=lambda m: m["median_pct"]) if ready else None
        if worst is None:
            verdict = "too_early"
        elif worst["median_pct"] <= charged:
            verdict = "covered"
        else:
            verdict = "higher"
        return {"charged_pct": round(charged, 4), "verdict": verdict, "min_checks": MIN_CHECKS, "keep": KEEP,
                "worst": worst["symbol"] if worst else None, "markets": markets}

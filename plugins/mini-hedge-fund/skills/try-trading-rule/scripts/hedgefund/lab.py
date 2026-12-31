"""The strategy lab: replay a daily robot with your own settings beside its usual ones.

Both versions run in one replay, so they trade the same days with the same fees and slippage, and
buy-and-hold is the yardstick. The replay is also cut in half: settings that only win in one half
were most likely fitted to those prices. The lab never touches the paper fund.
"""

from __future__ import annotations

import copy
import math

from .backtest import run_backtest, settled_times
from .luck import best_of, luck
from .market import DAY, Candle
from .robustness import span_words
from .strategies import DailyBreakout, DailyTrend, Strategy

ALL_BARS = 10**9

# What can be changed, within sensible bounds: (lowest, highest, kind, plain name)
LIMITS: dict[str, dict[str, tuple]] = {
    "trend1d": {
        "fast": (2, 100, int, "Fast average (days)"),
        "slow": (5, 300, int, "Slow average (days)"),
        "atr_stop": (0.0, 10.0, float, "Trailing stop (average daily ranges, 0 = off)"),
        "vol_target": (0.0, 2.0, float, "Calm-market size limit (yearly swing, 0 = always full size)"),
    },
    "breakout1d": {
        "high_days": (5, 250, int, "Buy above the highest close of (days)"),
        "low_days": (5, 250, int, "Sell below the lowest close of (days)"),
        "vol_target": (0.0, 2.0, float, "Calm-market size limit (yearly swing, 0 = always full size)"),
    },
}
ROBOTS = {"trend1d": DailyTrend, "breakout1d": DailyBreakout}
WARNING = ("Settings tuned on past prices always look better than they will do. "
           "Only the live paper fund, on prices nobody has seen yet, is a fair test.")


class LabError(ValueError):
    """A setting the lab can't use; the message says which and why, in plain words."""


def settings_form() -> dict:
    """What the dashboard shows: each robot's settings, their usual values and their bounds."""
    form = {}
    for robot_id, fields in LIMITS.items():
        defaults = ROBOTS[robot_id].params
        form[robot_id] = [
            {"key": key, "label": label, "min": low, "max": high, "step": 1 if kind is int else 0.1,
             "default": defaults[key]}
            for key, (low, high, kind, label) in fields.items()
        ]
    return form


def parse_settings(robot_id: str, raw: dict[str, str]) -> dict:
    if robot_id not in LIMITS:
        raise LabError(f"the lab works with the daily robots ({', '.join(LIMITS)}), not {robot_id!r}")
    settings = {}
    for key, text in raw.items():
        if key not in LIMITS[robot_id]:
            raise LabError(f"{robot_id} has no setting called {key!r}")
        low, high, kind, label = LIMITS[robot_id][key]
        try:
            value = float(text)
        except (TypeError, ValueError):
            raise LabError(f"{label}: {text!r} is not a number") from None
        if not math.isfinite(value):
            raise LabError(f"{label}: {text!r} is not a number")
        value += 0.0  # -0 is 0, so it is the same try
        if kind is int:
            if value != int(value):
                raise LabError(f"{label}: use a whole number, not {text}")
            value = int(value)
        if not low <= value <= high:
            raise LabError(f"{label}: use a value from {low:g} to {high:g}")
        settings[key] = value
    params = {**ROBOTS[robot_id].params, **settings}
    if robot_id == "trend1d" and params["fast"] >= params["slow"]:
        raise LabError("the fast average has to be shorter than the slow one")
    return settings


def _sleeve(result: dict, strategy_id: str) -> dict | None:
    row = next((row for row in result["strategies"] if row["id"] == strategy_id), None)
    if row is None:
        return None
    return {key: row[key] for key in ("return_pct", "trades", "win_rate", "max_drawdown_pct")}


def _until(candles: dict[str, list[Candle]], end: int) -> dict[str, list[Candle]]:
    return {symbol: [c for c in rows if c.t < end] for symbol, rows in candles.items()}


def run_lab(candles: dict[str, list[Candle]], robot_id: str, settings: dict, capital: float,
            fee: float, slippage: float, fund: list[Strategy] | None = None) -> dict:
    """The lab's answer: the whole replay and its two halves, yours against the usual settings.

    It covers the same days as the replay of ``fund`` (the fund's own robots), whatever the settings
    tried, so holding and the usual settings have one result on the page."""
    usual = ROBOTS[robot_id]()
    yours: Strategy = ROBOTS[robot_id](**settings)
    yours = copy.copy(yours)
    yours.id = f"{robot_id}-yours"  # both run in one replay, so they need their own sleeves
    pair = [yours, usual]

    times = sorted({c.t for rows in candles.values() for c in rows})
    luck_single = [None]

    def one(rows, start, label):
        result = run_backtest(rows, pair, capital, fee, slippage, bars=ALL_BARS, timeframe=DAY, label="1d",
                              keep_curves=label == "Whole replay", start=start)
        if result and "sleeve_curves" in result:
            luck_single[0] = luck(result["sleeve_curves"][yours.id])
        if result is None:
            return None
        return {"label": label, "from": result["from"], "to": result["to"], "bars": result["bars"],
                "span": span_words(result["bars"] * DAY), "hold_return_pct": result["benchmark_return_pct"],
                "yours": _sleeve(result, yours.id), "usual": _sleeve(result, usual.id)}

    if not times:
        raise LabError("there are no daily candles to replay yet; try again in a minute")
    start = settled_times(times, fund or pair)[0]
    whole = one(candles, start, "Whole replay")
    half = whole["bars"] // 2
    middle = times[-half] if half else times[-1]
    halves = [one(_until(candles, middle), start, "First half"),
              one(candles, middle, "Second half")] if half >= 30 else []
    periods = [whole] + [p for p in halves if p]
    return {
        "robot": robot_id,
        "name": usual.name,
        "settings": {**usual.params, **settings},
        "usual_settings": dict(usual.params),
        "periods": periods,
        "verdict": verdict(periods),
        "luck_single": luck_single[0],
        "warning": WARNING,
    }


def count_tries(result: dict, tried: dict) -> dict:
    """Add the honest count: how many settings were tried on these prices, and the luck figure for
    keeping the best of them. ``tried`` maps each settings tuple tried so far to its whole-replay return."""
    key = tuple(sorted(result["settings"].items()))
    tried[key] = result["periods"][0]["yours"]["return_pct"]
    tries, mine = len(tried), tried[key]
    best = mine >= max(tried.values())
    p = result.get("luck_single")
    result["tries"] = tries
    if p is None:
        return result
    adjusted = best_of(p, tries)
    result["luck_pct"] = round(adjusted * 100, 1)
    lead = f"Best of {tries} tries" if best else f"One of {tries} tries"
    if tries == 1:
        lead = "One try"
    if f"{abs(mine):.1f}" == "0.0":  # no trades, or a gain or loss too small to show
        result["luck_text"] = (f"{lead} on these prices. They ended about where they started (0.0%), "
                               "which is too little to tell apart from luck.")
        return result
    if mine <= 0:
        result["luck_text"] = f"{lead} on these prices. They lost money, so there is no edge here to tell apart from luck."
        return result
    chance = f"a robot with no edge would make money like this about {adjusted * 100:.0f}% of the time"
    if adjusted >= 0.05:
        tail = "so this could easily be luck."
    else:
        tail = "so luck alone is unlikely, though the two halves and the live fund matter more."
    result["luck_text"] = f"{lead} on these prices: {chance}, {tail}"
    return result


def verdict(periods: list[dict]) -> str:
    whole, halves = periods[0], periods[1:]
    yours, usual, hold = whole["yours"]["return_pct"], whole["usual"]["return_pct"], whole["hold_return_pct"]
    if abs(yours - usual) < 0.05:
        head = f"Your settings did the same as the usual ones over {whole['span']} ({yours:+.1f}%)."
    else:
        word = "more" if yours > usual else "less"
        head = (f"Your settings made {word} than the usual ones over {whole['span']}: "
                f"{yours:+.1f}% against {usual:+.1f}% (holding: {hold:+.1f}%).")
    if len(halves) == 2 and abs(yours - usual) >= 0.05:
        better = [p["yours"]["return_pct"] > p["usual"]["return_pct"] for p in halves]
        if all(better) and yours > usual:
            tail = " They also won in both halves, which is a better sign, though still not proof."
        elif any(better) and yours > usual:
            tail = " But they won in only one half, so they were most likely fitted to these prices."
        else:
            tail = ""
        head += tail
    return head

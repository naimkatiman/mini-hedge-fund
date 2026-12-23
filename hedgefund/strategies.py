"""Trading strategies. Add your own by subclassing Strategy and listing it in STRATEGIES.

A strategy only ever sees CLOSED candles (oldest first) and answers one question per candle:
buy, sell or wait. Long or flat only: "sell" closes the whole position.

``in_position`` is falsy when flat. When holding, it is the open Position (truthy), so built-in
strategies can read ``in_position.avg_entry`` and ``in_position.high_since_entry`` for stops.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

from .market import DAY, TIMEFRAME, Candle


@dataclass(frozen=True)
class Signal:
    action: str  # "buy" or "sell"
    reason: str  # plain English, shown in the trade blotter

    def __post_init__(self):
        if self.action not in ("buy", "sell"):
            raise ValueError(f"Signal action must be 'buy' or 'sell', got {self.action!r}")


# ----- indicator math -----

def ema_series(values: list[float], period: int) -> list[float | None]:
    """Exponential moving average, seeded with the simple average of the first ``period`` values."""
    out: list[float | None] = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    alpha = 2 / (period + 1)
    current = sum(values[:period]) / period
    out[period - 1] = current
    for index in range(period, len(values)):
        current += alpha * (values[index] - current)
        out[index] = current
    return out


def sma(values: list[float], period: int) -> float | None:
    """Simple average of the last ``period`` values."""
    if period <= 0 or len(values) < period:
        return None
    return sum(values[-period:]) / period


def zscore(values: list[float], period: int) -> float | None:
    """How many standard deviations the last value sits from its ``period`` average (None if flat)."""
    if period <= 1 or len(values) < period:
        return None
    window = values[-period:]
    mean = sum(window) / period
    deviation = math.sqrt(sum((value - mean) ** 2 for value in window) / period)  # population stdev
    if deviation <= 1e-12 * abs(mean):
        return None
    return (window[-1] - mean) / deviation


def atr(candles: list[Candle], period: int) -> float | None:
    """Average true range: the simple mean of the last ``period`` true ranges."""
    if period <= 0 or len(candles) < period + 1:
        return None
    ranges = []
    for previous, candle in zip(candles[-period - 1:-1], candles[-period:]):
        ranges.append(max(candle.h - candle.l, abs(candle.h - previous.c), abs(candle.l - previous.c)))
    return sum(ranges) / period


def volatility(candles: list[Candle], period: int) -> float | None:
    """Yearly volatility of the last ``period`` close-to-close moves (0.6 means 60% a year)."""
    if period < 2 or len(candles) < period + 1:
        return None
    closes = [candle.c for candle in candles[-period - 1:]]
    if min(closes) <= 0:
        return None
    moves = [math.log(b / a) for a, b in zip(closes, closes[1:])]
    spacing = statistics.median(b.t - a.t for a, b in zip(candles[-period - 1:], candles[-period:]))
    return statistics.stdev(moves) * math.sqrt(365 * DAY / spacing) if spacing > 0 else None


def format_price(price: float) -> str:
    """47,210 / 57.93 / 0.4321: enough digits to read, no more."""
    if abs(price) >= 1000:
        return f"{price:,.0f}"
    if abs(price) >= 1:
        return f"{price:,.2f}"
    return f"{price:.4f}"


# ----- strategies -----

class Strategy:
    """Base class. Subclasses set the class attributes and implement ``signal``."""

    id = "strategy"
    name = "Strategy"
    description = ""
    warmup = 1  # closed candles needed before the first signal
    timeframe = TIMEFRAME  # seconds per candle this strategy decides on: 15 minutes, or DAY
    params: dict = {}

    def __init__(self, **overrides):
        unknown = set(overrides) - set(type(self).params)
        if unknown:
            raise ValueError(f"unknown params for {self.id}: {sorted(unknown)}")
        self.params = {**type(self).params, **overrides}

    def signal(self, candles: list[Candle], in_position) -> Signal | None:
        raise NotImplementedError

    def size(self, candles: list[Candle]) -> float:
        """Share of the slot's money to put into a new position, 0 to 1. The rest stays in cash."""
        return 1.0

    def watch(self, candles: list[Candle], position, lookback: int) -> dict | None:
        """What would make this robot trade on the next candle, as a price level, or None.

        ``candles`` are every closed candle the fund holds; the next decision sees the newest
        ``lookback`` of them plus the next one. Returns {"side", "level", "text"}, where the robot
        acts if the next close is above (buy) or below (sell) ``level``; ``level`` is None when
        no single close can trigger it (``text`` says why)."""
        return None

    def indicators(self, candles: list[Candle]) -> dict:
        """Current indicator values for the dashboard (None while warming up)."""
        return {}


class TrendFollowing(Strategy):
    id = "trend"
    name = "Trend Following"
    description = "Buys when the short-term average climbs above the long-term average, sells when it drops back."
    params = {"fast": 20, "slow": 50, "atr_period": 14, "atr_stop": 3.0}

    @property
    def warmup(self) -> int:
        return self.params["slow"] + 1  # one extra candle to see the cross

    def _averages(self, candles):
        closes = [candle.c for candle in candles]
        return ema_series(closes, self.params["fast"]), ema_series(closes, self.params["slow"])

    def signal(self, candles, in_position):
        if len(candles) < self.warmup:
            return None
        fast, slow = self._averages(candles)
        before, now = fast[-2] - slow[-2], fast[-1] - slow[-1]
        f, s = self.params["fast"], self.params["slow"]
        levels = f"{format_price(fast[-1])} vs {format_price(slow[-1])}"
        if not in_position:
            if before <= 0 < now:
                return Signal("buy", f"EMA {f} crossed above EMA {s} ({levels})")
            return None
        if now < 0:  # below at all, not only a fresh cross: a cross missed while off must still sell
            verb = "crossed" if before >= 0 else "is"
            return Signal("sell", f"EMA {f} {verb} below EMA {s} ({levels})")
        return self._trailing_stop(candles, in_position)

    def _trailing_stop(self, candles, position):
        multiple = self.params["atr_stop"]
        high = getattr(position, "high_since_entry", None)
        if not multiple or not high:
            return None
        average_range = atr(candles, self.params["atr_period"])
        close = candles[-1].c
        if average_range and close < high - multiple * average_range:
            return Signal("sell", f"trailing stop: {format_price(close)} is more than {multiple:g}x ATR "
                                  f"below the highest close since entry ({format_price(high)})")
        return None

    def watch(self, candles, position, lookback):
        """The close that would make the averages cross. Both averages move linearly with the next
        close, so it can be solved for exactly on the same window the next decision will use."""
        history = candles[-(lookback - 1):]  # tomorrow's window drops the oldest of today's
        if len(history) + 1 < self.warmup:
            return None
        fast, slow = self._averages(history)
        f_prev, s_prev = fast[-1], slow[-1]
        a_f, a_s = 2 / (self.params["fast"] + 1), 2 / (self.params["slow"] + 1)
        cross = (s_prev * (1 - a_s) - f_prev * (1 - a_f)) / (a_f - a_s)  # fast == slow at this close
        f, s, unit = self.params["fast"], self.params["slow"], "day" if self.timeframe >= DAY else "candle"
        if not position:
            if f_prev - s_prev > 0:
                return {"side": "buy", "level": None,
                        "text": f"waits for a fresh cross: its {f}-{unit} average is already above its {s}-{unit} one"}
            return {"side": "buy", "level": cross, "text": f"buys on a close above ${format_price(cross)}, "
                                                           f"where its {f}- and {s}-{unit} averages would cross"}
        level, why = cross, f"where its {f}-{unit} average would drop under the {s}-{unit} one"
        high, multiple = getattr(position, "high_since_entry", None), self.params["atr_stop"]
        average_range = atr(candles, self.params["atr_period"])
        if multiple and high and average_range and high - multiple * average_range > level:
            level, why = high - multiple * average_range, f"about {multiple:g} average ranges under its best close"
        return {"side": "sell", "level": level, "text": f"sells on a close below ${format_price(level)}, {why}"}

    def indicators(self, candles):
        fast, slow = self._averages(candles)
        return {"ema_fast": fast[-1] if fast else None, "ema_slow": slow[-1] if slow else None}


class MeanReversion(Strategy):
    id = "meanrev"
    name = "Mean Reversion"
    description = "Buys when a price falls unusually far below its recent average, sells when it snaps back."
    params = {"window": 20, "entry_z": -2.0, "exit_z": 0.0, "stop_pct": 4.0}

    @property
    def warmup(self) -> int:
        return self.params["window"]

    def signal(self, candles, in_position):
        if len(candles) < self.warmup:
            return None
        window, entry_z = self.params["window"], self.params["entry_z"]
        close = candles[-1].c
        z = zscore([candle.c for candle in candles], window)
        if not in_position:
            if z is not None and z < entry_z:
                return Signal("buy", f"z-score {z:.2f} below {entry_z:g} "
                                     f"(price stretched under its {window}-bar average)")
            return None
        entry = getattr(in_position, "avg_entry", None)
        stop_pct = self.params["stop_pct"]
        if entry and stop_pct and close <= entry * (1 - stop_pct / 100):
            drop = (close / entry - 1) * 100
            return Signal("sell", f"stop-loss: {format_price(close)} is {drop:.1f}% from entry {format_price(entry)}")
        if z is None:
            return None
        if z > abs(entry_z):
            return Signal("sell", f"z-score {z:.2f} above +{abs(entry_z):g} (overshot its average)")
        if z >= self.params["exit_z"]:
            return Signal("sell", f"z-score back to {z:.2f} (reverted to mean)")
        return None

    def indicators(self, candles):
        return {"zscore": zscore([candle.c for candle in candles], self.params["window"])}


class VolatilitySized(Strategy):
    """Puts less money into a market while it is swinging hard, so one wild market cannot sink the fund."""

    def size(self, candles):
        target, now = self.params["vol_target"], volatility(candles, self.params["vol_window"])
        if not target:
            return 1.0
        return min(1.0, target / now) if now else 0.0


class DailyTrend(VolatilitySized, TrendFollowing):
    id = "trend1d"
    name = "Daily Trend"
    description = ("Buys when the 20-day average climbs above the 50-day average, sells when it drops back "
                   "or the price falls 3 average ranges from its high.")
    timeframe = DAY
    params = {**TrendFollowing.params, "vol_target": 0.4, "vol_window": 30}


class DailyBreakout(VolatilitySized):
    id = "breakout1d"
    name = "Daily Breakout"
    description = "Buys when a market closes above its highest close of 55 days, sells below its lowest of 20 days."
    timeframe = DAY
    params = {"high_days": 55, "low_days": 20, "vol_target": 0.4, "vol_window": 30}

    @property
    def warmup(self) -> int:
        return max(self.params["high_days"], self.params["low_days"], self.params["vol_window"]) + 1

    def _levels(self, candles):
        closes = [candle.c for candle in candles[:-1]]  # today is compared with the days before it
        return max(closes[-self.params["high_days"]:]), min(closes[-self.params["low_days"]:])

    def signal(self, candles, in_position):
        if len(candles) < self.warmup:
            return None
        close, (high, low) = candles[-1].c, self._levels(candles)
        if not in_position and close > high:
            return Signal("buy", f"closed at {format_price(close)}, above its {self.params['high_days']}-day high "
                                 f"({format_price(high)})")
        if in_position and close < low:
            return Signal("sell", f"closed at {format_price(close)}, below its {self.params['low_days']}-day low "
                                  f"({format_price(low)})")
        return None

    def watch(self, candles, position, lookback):
        if len(candles) + 1 < self.warmup:
            return None
        closes = [candle.c for candle in candles]
        if not position:
            high = max(closes[-self.params["high_days"]:])
            return {"side": "buy", "level": high,
                    "text": f"buys on a close above ${format_price(high)}, its highest close of {self.params['high_days']} days"}
        low = min(closes[-self.params["low_days"]:])
        return {"side": "sell", "level": low,
                "text": f"sells on a close below ${format_price(low)}, its lowest close of {self.params['low_days']} days"}

    def indicators(self, candles):
        if len(candles) < self.warmup:
            return {}
        high, low = self._levels(candles)
        return {"high_55d": high, "low_20d": low}


# What a new fund trades. Chosen on 2018-2022 prices, then checked once on 2023-2026 (docs/RESEARCH.md).
STRATEGIES: list[Strategy] = [DailyTrend(), DailyBreakout()]

# The original 15-minute robots. A fund that was started with them keeps them, so its record stays
# honest, but new funds do not get them: over 2024-2026 fees took nearly all of their money.
CLASSIC: list[Strategy] = [TrendFollowing(), MeanReversion()]

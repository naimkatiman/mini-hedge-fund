"""Paper-money accounting: one cash account split into strategy sleeves, fees, slippage, metrics.

Each strategy gets an equal sleeve of the capital, and inside a sleeve each symbol gets an equal
slot. A buy spends the slot's value (its allocation plus the slot's realized P&L), capped by the
sleeve's cash, so cash can never go negative. Long or flat only.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from .config import SLIPPAGE, TAKER_FEE

MIN_NOTIONAL = 1.0  # do not open dust positions
YEAR_SECONDS = 365 * 86_400
SHARPE_MIN_GAP_SECONDS = 15 * 60  # a step longer than this (and 3x the usual spacing) is a restart gap


def iso(t: float | None) -> str | None:
    """Epoch seconds -> '2026-12-20T12:01:00Z'."""
    if t is None:
        return None
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Position:
    strategy: str
    symbol: str
    qty: float
    avg_entry: float  # fill price including slippage
    opened_at: float
    high_since_entry: float  # highest close since entry, for trailing stops
    entry_fees: float  # buy fee, attributed to realized P&L when the position is sold

    def __bool__(self) -> bool:
        return self.qty > 0


@dataclass
class Trade:
    id: int
    t: float
    strategy: str
    symbol: str
    side: str
    qty: float
    price: float  # fill price including slippage
    fee: float
    notional: float
    realized_pnl: float | None
    reason: str

    def to_dict(self) -> dict:
        return {
            "id": self.id, "time": iso(self.t), "strategy": self.strategy, "symbol": self.symbol,
            "side": self.side, "qty": round(self.qty, 8), "price": round(self.price, 6),
            "fee": round(self.fee, 4), "notional": round(self.notional, 2),
            "realized_pnl": None if self.realized_pnl is None else round(self.realized_pnl, 2),
            "reason": self.reason,
        }


@dataclass
class Sleeve:
    strategy: str
    allocation: float
    cash: float
    slot_pnl: dict[str, float] = field(default_factory=dict)  # realized P&L per symbol slot
    trades: int = 0
    closed_trades: int = 0
    wins: int = 0
    realized: float = 0.0
    fees: float = 0.0
    slippage: float = 0.0  # what fills worse than the quoted price cost, in dollars


class Portfolio:
    """All money, positions and trades for one fund (live or backtest)."""

    def __init__(self, capital: float, strategy_ids: list[str], symbols: list[str],
                 fee: float = TAKER_FEE, slippage: float = SLIPPAGE):
        if capital <= 0 or not strategy_ids or not symbols:
            raise ValueError("a portfolio needs capital, strategies and symbols")
        self.starting_capital = float(capital)
        self.symbols = list(symbols)
        self.fee = fee
        self.slippage = slippage
        allocation = self.starting_capital / len(strategy_ids)
        self.sleeves = {
            sid: Sleeve(sid, allocation, allocation, {symbol: 0.0 for symbol in self.symbols})
            for sid in strategy_ids
        }
        self.positions: dict[tuple[str, str], Position] = {}
        self.trades: list[Trade] = []
        self.prices: dict[str, float] = {}
        self.next_trade_id = 1

    # ----- trading -----

    def position(self, strategy: str, symbol: str) -> Position | None:
        return self.positions.get((strategy, symbol))

    def slot_value(self, strategy: str, symbol: str) -> float:
        sleeve = self.sleeves[strategy]
        return sleeve.allocation / len(self.symbols) + sleeve.slot_pnl.get(symbol, 0.0)

    def buy(self, strategy: str, symbol: str, price: float, t: float, reason: str,
            size: float = 1.0) -> Trade | None:
        """Open a position with ``size`` (0 to 1) of the slot's value. None if already holding or nothing to spend."""
        if self.position(strategy, symbol) or price <= 0:
            return None
        sleeve = self.sleeves[strategy]
        budget = min(self.slot_value(strategy, symbol) * max(0.0, min(1.0, size)), sleeve.cash)
        if budget < MIN_NOTIONAL:
            return None
        fill = price * (1 + self.slippage)
        notional = budget / (1 + self.fee)  # notional + fee == budget
        fee = notional * self.fee
        qty = notional / fill
        sleeve.cash = max(0.0, sleeve.cash - notional - fee)
        sleeve.trades += 1
        sleeve.fees += fee
        sleeve.slippage += (fill - price) * qty
        self.positions[(strategy, symbol)] = Position(strategy, symbol, qty, fill, t, price, fee)
        self.prices.setdefault(symbol, price)
        return self._record(t, strategy, symbol, "buy", qty, fill, fee, notional, None, reason)

    def sell(self, strategy: str, symbol: str, price: float, t: float, reason: str) -> Trade | None:
        """Close the whole position. Realized P&L includes both the buy and the sell fee."""
        position = self.positions.get((strategy, symbol))
        if not position or price <= 0:
            return None
        del self.positions[(strategy, symbol)]
        sleeve = self.sleeves[strategy]
        fill = price * (1 - self.slippage)
        notional = position.qty * fill
        fee = notional * self.fee
        realized = (fill - position.avg_entry) * position.qty - fee - position.entry_fees
        sleeve.cash += notional - fee
        sleeve.slot_pnl[symbol] = sleeve.slot_pnl.get(symbol, 0.0) + realized
        sleeve.realized += realized
        sleeve.trades += 1
        sleeve.closed_trades += 1
        sleeve.wins += realized > 0
        sleeve.fees += fee
        sleeve.slippage += (price - fill) * position.qty
        return self._record(t, strategy, symbol, "sell", position.qty, fill, fee, notional, realized, reason)

    def _record(self, t, strategy, symbol, side, qty, fill, fee, notional, realized, reason) -> Trade:
        trade = Trade(self.next_trade_id, t, strategy, symbol, side, qty, fill, fee, notional, realized, reason)
        self.next_trade_id += 1
        self.trades.append(trade)
        return trade

    def mark(self, prices: dict[str, float]) -> None:
        """Update last known prices (used for equity and unrealized P&L)."""
        for symbol, price in prices.items():
            if price and price > 0:
                self.prices[symbol] = price

    # ----- valuation -----

    def _positions(self, strategy: str | None = None):
        return [p for p in self.positions.values() if strategy is None or p.strategy == strategy]

    def price_of(self, symbol: str, fallback: float) -> float:
        return self.prices.get(symbol, fallback)

    def market_value(self, strategy: str | None = None) -> float:
        return sum(p.qty * self.price_of(p.symbol, p.avg_entry) for p in self._positions(strategy))

    def unrealized(self, strategy: str | None = None) -> float:
        return sum((self.price_of(p.symbol, p.avg_entry) - p.avg_entry) * p.qty for p in self._positions(strategy))

    def open_entry_fees(self, strategy: str | None = None) -> float:
        return sum(p.entry_fees for p in self._positions(strategy))

    def cash(self, strategy: str | None = None) -> float:
        if strategy is not None:
            return self.sleeves[strategy].cash
        return sum(sleeve.cash for sleeve in self.sleeves.values())

    def equity(self, strategy: str | None = None) -> float:
        return self.cash(strategy) + self.market_value(strategy)

    def realized(self) -> float:
        return sum(sleeve.realized for sleeve in self.sleeves.values())

    def fees_paid(self) -> float:
        return sum(sleeve.fees for sleeve in self.sleeves.values())

    def slippage_paid(self, strategy: str | None = None) -> float:
        return sum(s.slippage for s in self.sleeves.values() if strategy is None or s.strategy == strategy)

    def split(self, strategy: str | None = None) -> dict:
        """Where the profit or loss came from, in dollars: price moves, minus fees, minus slippage.

        The three always add up to the P&L (equity minus allocation), open positions included.
        """
        if strategy is None:
            pnl, fees = self.equity() - self.starting_capital, self.fees_paid()
        else:
            pnl, fees = self.equity(strategy) - self.sleeves[strategy].allocation, self.sleeves[strategy].fees
        slip = self.slippage_paid(strategy)
        return {"price_moves": round(pnl + fees + slip, 2), "fees": round(-fees, 2), "slippage": round(-slip, 2)}

    def strategy_summary(self, strategy: str) -> dict:
        sleeve = self.sleeves[strategy]
        equity = self.equity(strategy)
        pnl = equity - sleeve.allocation
        return {
            "allocation": round(sleeve.allocation, 2),
            "equity": round(equity, 2),
            "pnl": round(pnl, 2),
            "return_pct": round(pnl / sleeve.allocation * 100, 2),
            "trades": sleeve.trades,
            "closed_trades": sleeve.closed_trades,
            "win_rate": round(sleeve.wins / sleeve.closed_trades * 100, 1) if sleeve.closed_trades else None,
            "exposure_pct": round(self.market_value(strategy) / equity * 100, 1) if equity > 0 else 0.0,
            "realized_pnl": round(sleeve.realized, 2),
            "unrealized_pnl": round(self.unrealized(strategy), 2),
            "fees_paid": round(sleeve.fees, 2),
            "slippage_paid": round(sleeve.slippage, 2),
            "split": self.split(strategy),
        }

    # ----- persistence -----

    def to_dict(self) -> dict:
        """Sleeves and settings; positions and trades are stored in their own tables."""
        return {
            "starting_capital": self.starting_capital, "symbols": self.symbols, "fee": self.fee,
            "slippage": self.slippage, "next_trade_id": self.next_trade_id,
            "sleeves": [asdict(sleeve) for sleeve in self.sleeves.values()],
        }

    @classmethod
    def from_dict(cls, data: dict, positions: list[Position], trades: list[Trade]) -> "Portfolio":
        sleeves = [Sleeve(**sleeve) for sleeve in data["sleeves"]]
        portfolio = cls(data["starting_capital"], [s.strategy for s in sleeves], data["symbols"],
                        data["fee"], data["slippage"])
        portfolio.sleeves = {sleeve.strategy: sleeve for sleeve in sleeves}
        portfolio.positions = {(p.strategy, p.symbol): p for p in positions}
        portfolio.trades = list(trades)
        portfolio.next_trade_id = max([data["next_trade_id"]] + [t.id + 1 for t in trades])
        return portfolio


class Benchmark:
    """Buy & hold: equal money into every symbol at its first known price, never sold.

    It pays the same entry fee and slippage as the strategies, so the comparison is fair.
    """

    def __init__(self, capital: float, symbols: list[str], fee: float = TAKER_FEE,
                 slippage: float = SLIPPAGE, entries: dict[str, float] | None = None):
        self.capital = capital
        self.symbols = list(symbols)
        self.fee = fee
        self.slippage = slippage
        self.entries = dict(entries or {})

    def ensure_entries(self, prices: dict[str, float]) -> None:
        for symbol in self.symbols:
            if symbol not in self.entries and prices.get(symbol):
                self.entries[symbol] = prices[symbol]

    def value(self, prices: dict[str, float]) -> float:
        per_symbol = self.capital / len(self.symbols)
        total = 0.0
        for symbol in self.symbols:
            entry = self.entries.get(symbol)
            if entry is None:
                total += per_symbol  # not bought yet: still cash
                continue
            qty = per_symbol / (1 + self.fee) / (entry * (1 + self.slippage))
            total += qty * prices.get(symbol, entry)
        return total


# ----- metrics -----

def pct_change(value: float, base: float) -> float:
    return (value / base - 1) * 100 if base else 0.0


def max_drawdown_pct(values: list[float]) -> float:
    """Largest peak-to-trough fall in percent, as a number <= 0 (0.0 with no history)."""
    peak, worst = None, 0.0
    for value in values:
        if peak is None or value > peak:
            peak = value
        elif peak > 0:
            worst = min(worst, (value / peak - 1) * 100)
    return worst


def sharpe_ratio(points: list[tuple[float, float]], min_points: int = 30) -> float | None:
    """Annualized Sharpe from (time, equity) snapshots. None until enough points or if flat.

    Snapshots are unevenly spaced (60 s while running, 5 minutes once thinned, days across a
    restart), so each return is weighted by its own duration, and steps that span a restart gap
    are left out instead of being counted as one ordinary period.
    """
    if len(points) < min_points:
        return None
    steps = [(t2 - t1, b / a - 1) for (t1, a), (t2, b) in zip(points, points[1:]) if a > 0 and t2 > t1]
    if not steps:
        return None
    longest = max(SHARPE_MIN_GAP_SECONDS, 3 * statistics.median(dt for dt, _ in steps))
    steps = [(dt, r) for dt, r in steps if dt <= longest]
    if len(steps) < 2:
        return None
    drift = sum(r for _, r in steps) / sum(dt for dt, _ in steps)  # per second
    variance = sum((r - drift * dt) ** 2 / dt for dt, r in steps) / (len(steps) - 1)  # per second
    if variance <= 0:
        return None
    return drift / math.sqrt(variance) * math.sqrt(YEAR_SECONDS)


def downsample(points: list, max_points: int) -> list:
    """Evenly thin a series to at most ``max_points``, always keeping the first and last."""
    if len(points) <= max_points:
        return list(points)
    if max_points < 2:
        return points[-max_points:] if max_points else []
    last = len(points) - 1
    indexes = sorted({round(i * last / (max_points - 1)) for i in range(max_points)})
    return [points[i] for i in indexes]


def bar_drift(values: list[float]) -> tuple[float, float] | None:
    """Mean and spread (standard deviation) of the log return from one bar to the next. None if too short."""
    steps = [math.log(b / a) for a, b in zip(values, values[1:]) if a > 0 and b > 0]
    if len(steps) < 30:
        return None
    mean = sum(steps) / len(steps)
    return mean, math.sqrt(sum((x - mean) ** 2 for x in steps) / (len(steps) - 1))


def versus_replay(live_return_pct: float, live_bars: float, drift: float, spread: float,
                  min_bars: float) -> dict:
    """Score the live record against what the replay expected over the same length of time.

    The replay's bar-to-bar drift and spread give an expected return and a range that covers about
    19 times in 20 (2 spreads either side) if live trading behaves like the replay. Outside it,
    something differs: the market, the costs, or the rule itself.
    """
    if live_bars < min_bars:
        return {"verdict": "too_early", "expected_pct": None, "low_pct": None, "high_pct": None}
    centre, width = drift * live_bars, 2 * spread * math.sqrt(live_bars)
    pct = lambda x: round((math.exp(x) - 1) * 100, 2)
    live = math.log(max(1e-9, 1 + live_return_pct / 100))
    verdict = "as_expected" if abs(live - centre) <= width else ("worse" if live < centre else "better")
    return {"verdict": verdict, "expected_pct": pct(centre), "low_pct": pct(centre - width), "high_pct": pct(centre + width)}


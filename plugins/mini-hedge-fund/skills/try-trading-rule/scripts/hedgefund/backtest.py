"""Replay the strategies over recent closed candles with the same Portfolio the live fund uses.

``trade_closed_candle`` is the single decision path: the live engine calls it for each newly
closed candle, and ``run_backtest`` calls it bar by bar over history.
"""

from __future__ import annotations

from .config import SLIPPAGE, TAKER_FEE
from .market import DAY, TIMEFRAME, Candle
from .portfolio import Benchmark, Portfolio, Position, Trade, bar_drift, downsample, iso, max_drawdown_pct, pct_change
from .strategies import Strategy

LOOKBACK = 300  # closed candles handed to a strategy (enough for EMA 50 to settle)
BACKTEST_BARS = 672  # 7 days of 15-minute candles
WARMUP_MULTIPLE = 3  # history before the first replayed bar, in multiples of the longest warm-up
MIN_SETTLED_BARS = 96  # with less data than warm-up + one day, replay everything instead
MAX_CURVE_POINTS = 500
MAX_TRADES = 100


def position_size(strategy: Strategy, portfolio: Portfolio, symbol: str, window: list[Candle]) -> float:
    """The strategy's own size, then its risk limits if it has any (the hunted rules do)."""
    size = strategy.size(window)
    limit = getattr(strategy, "risk_limit", None)
    return limit(portfolio, symbol, window, size) if limit else size


def trade_closed_candle(portfolio: Portfolio, strategies: list[Strategy], symbol: str,
                        candles: list[Candle], price: float, t: float) -> list[Trade]:
    """Ask each strategy about the newest closed candle and fill its signal at ``price``."""
    window = candles[-LOOKBACK:]
    close = window[-1].c
    trades = []
    for strategy in strategies:
        if hasattr(strategy, "observe"):
            strategy.observe(portfolio)  # rules with a risk wall follow their own high
        position = portfolio.position(strategy.id, symbol)
        if position:
            position.high_since_entry = max(position.high_since_entry, close)
        signal = strategy.signal(window, position or False)
        trade = None
        if signal and signal.action == "buy" and not position:
            trade = portfolio.buy(strategy.id, symbol, price, t, signal.reason,
                                  position_size(strategy, portfolio, symbol, window))
        elif signal and signal.action == "sell" and position:
            trade = portfolio.sell(strategy.id, symbol, price, t, signal.reason)
        if trade:
            trades.append(trade)
    return trades


def standing_position(strategy: Strategy, candles: list[Candle]) -> Position | None:
    """What the rule would be holding now had it followed these candles from the start, or None."""
    position = None
    for end in range(strategy.warmup, len(candles) + 1):
        window = candles[max(0, end - LOOKBACK):end]
        close = window[-1].c
        if position:
            position.high_since_entry = max(position.high_since_entry, close)
        signal = strategy.signal(window, position or False)
        if signal and signal.action == "buy" and not position:
            position = Position(strategy.id, "", 1.0, close, window[-1].t, close, 0.0)
        elif signal and signal.action == "sell":
            position = None
    return position


def catch_up(portfolio: Portfolio, strategy: Strategy, symbol: str, candles: list[Candle],
             price: float, t: float) -> list[Trade]:
    """Bring one slot in line with its rule after a gap: join a move already running, or leave one that ended.

    Used for daily strategies when a fund starts or was off for days. Waiting for the next fresh signal
    could take months, and an exit missed while off would leave the fund holding through a fall.
    """
    window, held = candles[-LOOKBACK:], portfolio.position(strategy.id, symbol)
    standing = standing_position(strategy, candles)
    if standing and held:
        held.high_since_entry = standing.high_since_entry  # counts the days the fund was off
        return []
    if standing:
        since = iso(standing.opened_at)[:10]
        trade = portfolio.buy(strategy.id, symbol, price, t, f"joined a move that started on {since}",
                              position_size(strategy, portfolio, symbol, window))
        if trade:
            portfolio.position(strategy.id, symbol).high_since_entry = max(standing.high_since_entry, price)
    elif held:
        trade = portfolio.sell(strategy.id, symbol, price, t, "the move ended while the fund was off")
    else:
        trade = None
    return [trade] if trade else []


def verdict(fund_return: float, benchmark_return: float, seconds: float) -> str:
    days = round(seconds / 86_400)
    if days >= 1:
        span = f"{days} day{'s' if days != 1 else ''}"
    else:
        hours = max(1, round(seconds / 3600))
        span = f"{hours} hour{'s' if hours != 1 else ''}"
    return f"Over the last {span} the fund returned {fund_return:+.2f}% vs buy-and-hold {benchmark_return:+.2f}%."


def settled_times(times: list[int], strategies: list[Strategy]) -> list[int]:
    """The candle times left to replay once these strategies have had their warm-up."""
    warmup = WARMUP_MULTIPLE * max(strategy.warmup for strategy in strategies)
    return times[warmup:] if len(times) - warmup >= MIN_SETTLED_BARS else times


def drift_of(values: list[float]) -> list[float] | None:
    found = bar_drift(values)
    return None if found is None else [round(found[0], 8), round(found[1], 8)]


def run_backtest(candles_by_symbol: dict[str, list[Candle]], strategies: list[Strategy], capital: float,
                 fee: float = TAKER_FEE, slippage: float = SLIPPAGE, bars: int = BACKTEST_BARS,
                 timeframe: int = TIMEFRAME, label: str = "15m", keep_curves: bool = False,
                 start: int | None = None) -> dict | None:
    """Replay the last ``bars`` candle times. Earlier candles serve as warm-up history.

    The first replayed bar gets at least 3x the longest strategy warm-up of history (153 candles
    for EMA 50), so its averages are settled like the live ones; with 719 Kraken candles that
    leaves about 6 days. The verdict states the span actually replayed. ``start`` replays from that
    candle time instead, whatever the warm-up.
    Returns the State JSON ``backtest`` object (plus a ``trades`` list), or None without data.
    """
    symbols = [symbol for symbol, candles in candles_by_symbol.items() if candles]
    if not symbols or not strategies:
        return None
    portfolio = Portfolio(capital, [s.id for s in strategies], symbols, fee, slippage)
    benchmark = Benchmark(capital, symbols, fee, slippage)
    times = sorted({candle.t for symbol in symbols for candle in candles_by_symbol[symbol]})
    times = settled_times(times, strategies) if start is None else [t for t in times if t >= start]
    times = times[-bars:]
    cursor = {symbol: 0 for symbol in symbols}
    curve: list[tuple[float, float, float]] = []
    started: set[str] = set()
    sleeve_curves: dict[str, list[float]] = {s.id: [] for s in strategies}

    for t in times:
        for symbol in symbols:
            candles = candles_by_symbol[symbol]
            end = cursor[symbol]
            while end < len(candles) and candles[end].t <= t:
                end += 1
            cursor[symbol] = end
            if end == 0 or candles[end - 1].t != t:
                continue  # this market has no candle at this time
            history = candles[max(0, end - LOOKBACK):end]
            portfolio.mark({symbol: history[-1].c})
            if symbol not in started and timeframe >= DAY:  # start the way a new live fund does
                started.add(symbol)
                for strategy in strategies:
                    catch_up(portfolio, strategy, symbol, candles[:end], history[-1].c, t + timeframe)
                continue
            trade_closed_candle(portfolio, strategies, symbol, history, history[-1].c, t + timeframe)
        benchmark.ensure_entries(portfolio.prices)
        curve.append((t + timeframe, portfolio.equity(), benchmark.value(portfolio.prices)))
        for strategy in strategies:
            sleeve_curves[strategy.id].append(portfolio.equity(strategy.id))

    fund_return = pct_change(curve[-1][1], capital)
    benchmark_return = pct_change(curve[-1][2], capital)
    strategy_rows = []
    for strategy in strategies:
        summary = portfolio.strategy_summary(strategy.id)
        strategy_rows.append({
            "id": strategy.id,
            "return_pct": summary["return_pct"],
            "trades": summary["trades"],
            "win_rate": summary["win_rate"],
            "split": summary["split"],
            "bar_drift": drift_of(sleeve_curves[strategy.id]),
            "max_drawdown_pct": round(max_drawdown_pct(sleeve_curves[strategy.id]), 2),
        })
    start, end = times[0], times[-1] + timeframe
    extra = {"sleeve_curves": {sid: list(values) for sid, values in sleeve_curves.items()}} if keep_curves else {}
    return {
        **extra,
        "from": iso(start),
        "to": iso(end),
        "bars": len(times),
        "timeframe": label,
        "bar_seconds": timeframe,
        "account": {
            "return_pct": round(fund_return, 2),
            "max_drawdown_pct": round(max_drawdown_pct([point[1] for point in curve]), 2),
            "trades": len(portfolio.trades),
            "split": portfolio.split(),
        },
        "benchmark_return_pct": round(benchmark_return, 2),
        "benchmark_max_drawdown_pct": round(max_drawdown_pct([point[2] for point in curve]), 2),
        "strategies": strategy_rows,
        "equity_curve": [
            {"t": iso(t), "equity": round(equity, 2), "benchmark": round(bench, 2)}
            for t, equity, bench in downsample(curve, MAX_CURVE_POINTS)
        ],
        "trades": [trade.to_dict() for trade in reversed(portfolio.trades[-MAX_TRADES:])],
        "verdict": verdict(fund_return, benchmark_return, end - start),
    }

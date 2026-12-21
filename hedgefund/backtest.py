"""Replay the strategies over recent closed candles with the same Portfolio the live fund uses.

``trade_closed_candle`` is the single decision path: the live engine calls it for each newly
closed candle, and ``run_backtest`` calls it bar by bar over history.
"""

from __future__ import annotations

from .config import SLIPPAGE, TAKER_FEE
from .market import TIMEFRAME, Candle
from .portfolio import Benchmark, Portfolio, Trade, downsample, iso, max_drawdown_pct, pct_change
from .strategies import Strategy

LOOKBACK = 300  # closed candles handed to a strategy (enough for EMA 50 to settle)
BACKTEST_BARS = 672  # 7 days of 15-minute candles
WARMUP_MULTIPLE = 3  # history before the first replayed bar, in multiples of the longest warm-up
MIN_SETTLED_BARS = 96  # with less data than warm-up + one day, replay everything instead
MAX_CURVE_POINTS = 500
MAX_TRADES = 100


def trade_closed_candle(portfolio: Portfolio, strategies: list[Strategy], symbol: str,
                        candles: list[Candle], price: float, t: float) -> list[Trade]:
    """Ask each strategy about the newest closed candle and fill its signal at ``price``."""
    window = candles[-LOOKBACK:]
    close = window[-1].c
    trades = []
    for strategy in strategies:
        position = portfolio.position(strategy.id, symbol)
        if position:
            position.high_since_entry = max(position.high_since_entry, close)
        signal = strategy.signal(window, position or False)
        trade = None
        if signal and signal.action == "buy" and not position:
            trade = portfolio.buy(strategy.id, symbol, price, t, signal.reason)
        elif signal and signal.action == "sell" and position:
            trade = portfolio.sell(strategy.id, symbol, price, t, signal.reason)
        if trade:
            trades.append(trade)
    return trades


def verdict(fund_return: float, benchmark_return: float, seconds: float) -> str:
    days = round(seconds / 86_400)
    if days >= 1:
        span = f"{days} day{'s' if days != 1 else ''}"
    else:
        hours = max(1, round(seconds / 3600))
        span = f"{hours} hour{'s' if hours != 1 else ''}"
    return f"Over the last {span} the fund returned {fund_return:+.2f}% vs buy-and-hold {benchmark_return:+.2f}%."


def run_backtest(candles_by_symbol: dict[str, list[Candle]], strategies: list[Strategy], capital: float,
                 fee: float = TAKER_FEE, slippage: float = SLIPPAGE, bars: int = BACKTEST_BARS,
                 timeframe: int = TIMEFRAME, label: str = "15m") -> dict | None:
    """Replay the last ``bars`` candle times. Earlier candles serve as warm-up history.

    The first replayed bar gets at least 3x the longest strategy warm-up of history (153 candles
    for EMA 50), so its averages are settled like the live ones; with 719 Kraken candles that
    leaves about 6 days. The verdict states the span actually replayed.
    Returns the State JSON ``backtest`` object (plus a ``trades`` list), or None without data.
    """
    symbols = [symbol for symbol, candles in candles_by_symbol.items() if candles]
    if not symbols or not strategies:
        return None
    portfolio = Portfolio(capital, [s.id for s in strategies], symbols, fee, slippage)
    benchmark = Benchmark(capital, symbols, fee, slippage)
    times = sorted({candle.t for symbol in symbols for candle in candles_by_symbol[symbol]})
    warmup = WARMUP_MULTIPLE * max(strategy.warmup for strategy in strategies)
    if len(times) - warmup >= MIN_SETTLED_BARS:
        times = times[warmup:]
    times = times[-bars:]
    cursor = {symbol: 0 for symbol in symbols}
    curve: list[tuple[float, float, float]] = []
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
            "max_drawdown_pct": round(max_drawdown_pct(sleeve_curves[strategy.id]), 2),
        })
    start, end = times[0], times[-1] + timeframe
    return {
        "from": iso(start),
        "to": iso(end),
        "bars": len(times),
        "timeframe": label,
        "account": {
            "return_pct": round(fund_return, 2),
            "max_drawdown_pct": round(max_drawdown_pct([point[1] for point in curve]), 2),
            "trades": len(portfolio.trades),
        },
        "benchmark_return_pct": round(benchmark_return, 2),
        "strategies": strategy_rows,
        "equity_curve": [
            {"t": iso(t), "equity": round(equity, 2), "benchmark": round(bench, 2)}
            for t, equity, bench in downsample(curve, MAX_CURVE_POINTS)
        ],
        "trades": [trade.to_dict() for trade in reversed(portfolio.trades[-MAX_TRADES:])],
        "verdict": verdict(fund_return, benchmark_return, end - start),
    }

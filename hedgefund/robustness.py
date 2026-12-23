"""Long replays: run the same strategies on 1-hour, 4-hour and daily candles.

A 7-day replay on 15-minute candles is a tiny sample. The long replays ask the honest follow-up:
does the result hold up over weeks, months and more than a year? Each one uses the same
``run_backtest`` (same code, fees and slippage), on the newest ~720 candles the feed offers at
that interval, after the usual warm-up. Nothing here touches the paper fund.
"""

from __future__ import annotations

import time
from typing import Callable, Iterable

from .backtest import run_backtest
from .market import HISTORY_TIMEFRAMES, TIMEFRAME, Candle, describe_error
from .portfolio import downsample, iso
from .strategies import Strategy

ALL_BARS = 10**9  # replay everything after the warm-up
SPARK_POINTS = 60
REFRESH_SECONDS = 6 * 3600  # long candles change slowly; refresh a few times a day
RETRY_SECONDS = 10 * 60  # after a failed fetch


def span_words(seconds: float) -> str:
    """'7 days', '3 weeks', '3 months', '1.5 years': the span a replay covered, in plain words."""
    days = seconds / 86_400
    if days < 14:
        whole = max(1, round(days))
        return f"{whole} day{'s' if whole != 1 else ''}"
    if days < 60:
        return f"{round(days / 7)} weeks"
    if days < 365:
        months = round(days / 30.44)
        return f"{months} month{'s' if months != 1 else ''}"
    years = round(days / 365.25 * 2) / 2
    return f"{years:g} year{'s' if years != 1 else ''}"


def period_row(result: dict, timeframe: str, strategies: list[Strategy]) -> dict:
    """The table row for one replay: what the fund, buy-and-hold and each strategy returned."""
    names = {strategy.id: strategy.name for strategy in strategies}
    hold = result["benchmark_return_pct"]
    span = _seconds(result["from"], result["to"])
    curve = result.get("equity_curve") or []
    return {
        "timeframe": timeframe,
        "span": span_words(span),
        "days": round(span / 86_400, 1),
        "from": result["from"],
        "to": result["to"],
        "bars": result["bars"],
        "fund_return_pct": result["account"]["return_pct"],
        "fund_max_drawdown_pct": result["account"]["max_drawdown_pct"],
        "benchmark_return_pct": hold,
        "benchmark_max_drawdown_pct": result["benchmark_max_drawdown_pct"],
        "strategies": [
            {
                "id": row["id"],
                "name": names.get(row["id"], row["id"]),
                "return_pct": row["return_pct"],
                "trades": row["trades"],
                "win_rate": row["win_rate"],
                "max_drawdown_pct": row["max_drawdown_pct"],
                "beat_hold": row["return_pct"] > hold,
            }
            for row in result["strategies"]
        ],
        "curve": [
            {"equity": point["equity"], "benchmark": point["benchmark"]}
            for point in downsample(curve, SPARK_POINTS)
        ],
    }


def _seconds(start_iso: str, end_iso: str) -> float:
    from datetime import datetime

    def parse(text: str) -> float:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()

    return parse(end_iso) - parse(start_iso)


def summarize(periods: list[dict], strategies: list[Strategy]) -> dict:
    """How many periods each strategy beat buy-and-hold in, and one honest sentence about it."""
    tally = []
    for strategy in strategies:
        rows = [s for period in periods for s in period["strategies"] if s["id"] == strategy.id]
        edge = sum(s["return_pct"] - period["benchmark_return_pct"]
                   for period in periods for s in period["strategies"] if s["id"] == strategy.id)
        tally.append({"id": strategy.id, "name": strategy.name,
                      "beat": sum(1 for s in rows if s["beat_hold"]), "of": len(rows),
                      "edge_points": round(edge, 2)})
    if not periods:
        return {"strategies": tally, "verdict": None}
    longest = periods[-1]["span"]
    best = max(tally, key=lambda row: (row["beat"], row["edge_points"]))
    nobody = "Neither strategy" if len(tally) == 2 else "No strategy"
    n = best["of"]
    if best["beat"] == n and n >= 2:
        verdict = f"{best['name']} beat buy-and-hold in every period tested, up to {longest}."
    elif best["beat"] * 2 > n:
        verdict = f"{best['name']} beat buy-and-hold in {best['beat']} of {n} periods, up to {longest}."
    elif best["beat"] == 0:
        verdict = (f"{nobody} beat buy-and-hold in any period tested, up to {longest}. "
                   "That is a common, honest result: simple rules rarely beat holding after fees.")
    else:
        verdict = (f"No strategy beat buy-and-hold in most periods tested (best: {best['name']}, "
                   f"{best['beat']} of {n}). A good short replay can be luck.")
    return {"strategies": tally, "verdict": verdict}


def long_replays(fetch_history: Callable[[str, int], list[Candle]], symbols: Iterable[str],
                 strategies: list[Strategy], capital: float, fee: float, slippage: float,
                 timeframes: Iterable[str] = tuple(HISTORY_TIMEFRAMES)) -> tuple[list[dict], dict[str, str]]:
    """(rows, errors by timeframe). A timeframe is skipped when no symbol has candles for it."""
    symbols = list(symbols)
    rows, errors = [], {}
    for name in timeframes:
        seconds = HISTORY_TIMEFRAMES[name]
        candles, failed = {}, {}
        for symbol in symbols:
            try:
                candles[symbol] = fetch_history(symbol, seconds)
            except Exception as exc:
                failed[symbol] = describe_error(exc)
        result = run_backtest(candles, strategies, capital, fee, slippage, bars=ALL_BARS,
                              timeframe=seconds, label=name) if candles else None
        if result is None:
            errors[name] = "; ".join(f"{s}: {e}" for s, e in failed.items()) or "no candles"
            continue
        row = period_row(result, name, strategies)
        if failed:
            row["missing"] = failed  # replayed without these markets; the table says so
        rows.append(row)
    return rows, errors


def robustness_state(short_replay: dict | None, long_rows: list[dict], errors: dict[str, str],
                     strategies: list[Strategy], computed_at: float | None) -> dict:
    """The State JSON ``robustness`` object: the 15-minute replay first, then the long replays."""
    periods = []
    if short_replay and short_replay.get("strategies"):
        periods.append(period_row(short_replay, short_replay.get("timeframe", "15m"), strategies))
    periods.extend(long_rows)
    summary = summarize(periods, strategies)
    return {
        "computed_at": iso(computed_at) if computed_at else None,
        "periods": periods,
        "errors": errors,
        "strategies": summary["strategies"],
        "verdict": summary["verdict"],
        "pending": computed_at is None,
    }


def format_table(state: dict, demo: bool = False, traded: str | None = None) -> str:
    """The terminal table printed by ``--long-replay``."""
    periods = state["periods"]
    names = [row["name"] for row in state["strategies"]]
    if not periods:
        return ("Can't reach the price feeds, so there is nothing to replay. Check your internet connection, "
                "or try --demo to see it on made-up prices.")
    lines = []
    header = ["Candles", "Period", "Buy & hold"] + names
    table = [header]
    for period in periods:
        cells = [period["timeframe"], period["span"], f"{period['benchmark_return_pct']:+.2f}%"]
        for name in names:
            row = next((s for s in period["strategies"] if s["name"] == name), None)
            if row is None:
                cells.append("n/a")
                continue
            mark = "beat" if row["beat_hold"] else "lost"
            cells.append(f"{row['return_pct']:+.2f}% {mark} ({row['trades']} trades)")
        table.append(cells)
    widths = [max(len(r[i]) for r in table) for i in range(len(header))]
    for i, row in enumerate(table):
        lines.append("  ".join(cell.ljust(widths[j]) for j, cell in enumerate(row)).rstrip())
        if i == 0:
            lines.append("  ".join("-" * w for w in widths))
    for name, error in state["errors"].items():
        lines.append(f"{name}: not available ({error})")
    for period in periods:
        if period.get("missing"):
            lines.append(f"{period['timeframe']}: replayed without {', '.join(period['missing'])} (no candles)")
    if state["verdict"]:
        lines += ["", state["verdict"]]
    longest = periods[-1]
    if longest.get("benchmark_max_drawdown_pct") is not None:
        falls = ", ".join(f"{s['name']} {s['max_drawdown_pct']:.1f}%" for s in longest["strategies"])
        lines.append(f"Worst fall over {longest['span']}: {falls}, buy and hold {longest['benchmark_max_drawdown_pct']:.1f}%.")
    if traded:
        lines.append(f"The paper fund trades the {traded} row. The faster rows show what trading more often costs.")
    lines.append("Fees and slippage charged on every trade. " +
                 ("DEMO: made-up prices." if demo else "Paper money only. Not financial advice."))
    return "\n".join(lines)


def compute(feed, symbols: list[str], strategies: list[Strategy], capital: float, fee: float, slippage: float,
            short_candles: dict[str, list[Candle]] | None = None, clock: Callable[[], float] = time.time) -> dict:
    """Everything ``--long-replay`` needs in one call: fetch, replay and summarise."""
    short = None
    if short_candles is None:
        short_candles = {}
        for symbol in symbols:
            try:
                short_candles[symbol] = feed.candles(symbol)
            except Exception:
                continue
    if short_candles:
        short = run_backtest(short_candles, strategies, capital, fee, slippage, timeframe=TIMEFRAME, label="15m")
    rows, errors = long_replays(feed.history, symbols, strategies, capital, fee, slippage)
    if short is None:
        errors = {"15m": "no candles", **errors}
    return robustness_state(short, rows, errors, strategies, clock())

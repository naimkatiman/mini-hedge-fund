#!/usr/bin/env python3
"""Re-run the test behind the daily robots (docs/RESEARCH.md) with the fund's own code. No key, no installs.

    python scripts/research.py              download daily prices from Binance's public data, then replay
    python scripts/research.py --data DIR   keep the downloaded prices in DIR and reuse them
    python scripts/research.py --classic    the original 15-minute robots since 2024 (a minute or two)

The rules were picked on prices up to the end of 2022. The years after that were looked at once.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
import time
import urllib.request
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hedgefund import backtest  # noqa: E402
from hedgefund.config import SLIPPAGE, TAKER_FEE  # noqa: E402
from hedgefund.market import DAY, TIMEFRAME, Candle  # noqa: E402
from hedgefund.portfolio import max_drawdown_pct  # noqa: E402
from hedgefund.strategies import CLASSIC, DailyBreakout, DailyTrend, MeanReversion  # noqa: E402

PAIRS = {"BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT", "GOLD": "PAXGUSDT"}
START = int(datetime(2018, 1, 1, tzinfo=timezone.utc).timestamp())
CLASSIC_START = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp())
CUT = int(datetime(2023, 1, 1, tzinfo=timezone.utc).timestamp())
RULES = {
    "Daily breakout": lambda: DailyBreakout(),
    "Daily trend": lambda: DailyTrend(),
    "Breakout, full size": lambda: DailyBreakout(vol_target=0),
    "Trend, full size": lambda: DailyTrend(vol_target=0),
    "Dip buyer, daily": lambda: MeanReversion(),
}


def download(symbol: str, seconds: int = DAY) -> list[list[float]]:
    rows, t = [], START if seconds == DAY else CLASSIC_START
    while True:
        url = ("https://data-api.binance.vision/api/v3/klines?limit=1000"
               f"&interval={'1d' if seconds == DAY else '15m'}&symbol={PAIRS[symbol]}&startTime={t * 1000}")
        with urllib.request.urlopen(url, timeout=15) as response:
            page = json.load(response)
        rows += [[row[0] // 1000, *map(float, row[1:6])] for row in page if row[6] < time.time() * 1000]
        if len(page) < 1000:
            return rows
        t = page[-1][0] // 1000 + seconds


def load(folder: Path | None, seconds: int = DAY) -> dict[str, list[Candle]]:
    def one(symbol):
        path = folder / f"{PAIRS[symbol]}_{'1d' if seconds == DAY else '15m'}.json" if folder else None
        if path and path.exists():
            return json.loads(path.read_text())
        rows = download(symbol, seconds)
        if path:
            folder.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(rows))
        return rows

    with ThreadPoolExecutor(4) as pool:
        return {s: [Candle(int(r[0]), *r[1:6]) for r in rows] for s, rows in zip(PAIRS, pool.map(one, PAIRS))}


def luck(curve: list[float], block: int = 20, runs: int = 5000) -> float:
    """Chance that a rule with no edge does this well: resample 20-day blocks with the average gain removed."""
    moves = [b / a - 1 for a, b in zip(curve, curve[1:])]
    mean, n = statistics.fmean(moves), len(moves)
    sums = [sum(moves[(i + k) % n] - mean for k in range(block)) for i in range(n)]
    rng = random.Random(7)
    blocks = max(1, n // block)
    return sum(sum(rng.choices(sums, k=blocks)) / (blocks * block) >= mean for _ in range(runs)) / runs


def describe(curve: list[float]) -> dict:
    moves = [b / a - 1 for a, b in zip(curve, curve[1:])]
    spread = statistics.pstdev(moves)
    return {"return": curve[-1] / 10_000 * 100 - 100, "fall": max_drawdown_pct(curve),
            "sharpe": statistics.fmean(moves) / spread * math.sqrt(365) if spread else 0.0, "luck": luck(curve)}


def replay(job) -> tuple:
    name, period, candles = job
    backtest.MAX_CURVE_POINTS = 10**9  # every day, not the dashboard's shortened curve
    if period == "chosen on":
        candles = {s: [c for c in rows if c.t < CUT] for s, rows in candles.items()}
        bars = 10**9
    else:
        bars = max(sum(c.t >= CUT for c in rows) for rows in candles.values())
    result = backtest.run_backtest(candles, [RULES[name]()], 10_000, TAKER_FEE, SLIPPAGE, bars=bars, timeframe=DAY, label="1d")
    markets = {}
    for symbol, rows in candles.items():
        one = backtest.run_backtest({symbol: rows}, [RULES[name]()], 10_000, TAKER_FEE, SLIPPAGE, bars=bars, timeframe=DAY)
        markets[symbol] = one["account"]["return_pct"] if one else None
    curve = result["equity_curve"]
    return (name, period, result["from"][:10], result["to"][:10], describe([p["equity"] for p in curve]),
            describe([p["benchmark"] for p in curve]), result["account"]["trades"], markets)


def classic(job) -> str:
    symbol, rows = job
    result = backtest.run_backtest({symbol: rows}, CLASSIC, 10_000, TAKER_FEE, SLIPPAGE, bars=10**9)
    robots = "  ".join(f"{s['id']} {s['return_pct']:+.1f}% ({s['trades']} trades)" for s in result["strategies"])
    return f"{symbol:5} {result['from'][:10]} to {result['to'][:10]}  hold {result['benchmark_return_pct']:+.1f}%  {robots}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", type=Path, help="folder to keep the downloaded prices in")
    parser.add_argument("--classic", action="store_true", help="replay the original 15-minute robots instead")
    args = parser.parse_args()
    if args.classic:
        with ProcessPoolExecutor(4) as pool:
            for line in pool.map(classic, load(args.data, TIMEFRAME).items()):
                print(line, flush=True)
        return 0
    candles = load(args.data)
    jobs = [(name, period, candles) for period in ("chosen on", "held back") for name in RULES]
    with ProcessPoolExecutor(4) as pool:
        rows = list(pool.map(replay, jobs))
    for period in ("chosen on", "held back"):
        group = [row for row in rows if row[1] == period]
        print(f"\nPrices the rules were {period}: {group[0][2]} to {group[0][3]}")
        print(f"{'':22}{'Return':>10}{'Worst fall':>12}{'Sharpe':>8}{'Luck':>8}{'Trades':>8}   Each market alone")
        for name, _, _, _, own, _, trades, markets in group:
            each = "  ".join(f"{s} {v:+.0f}%" for s, v in markets.items() if v is not None)
            print(f"{name:22}{own['return']:>+9.1f}%{own['fall']:>11.1f}%{own['sharpe']:>8.2f}{own['luck']:>7.1%}{trades:>8}   {each}")
        hold = group[0][5]
        print(f"{'Buy and hold':22}{hold['return']:>+9.1f}%{hold['fall']:>11.1f}%{hold['sharpe']:>8.2f}{hold['luck']:>7.1%}")
    print("\nLuck: how often a rule with no edge would do this well. Fees and slippage are charged on every trade.")
    print("Past prices, paper money. Not financial advice.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

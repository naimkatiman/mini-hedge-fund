"""The strategy hunter: proposes daily rules, tests them with fees, kills what fails on prices it never saw.

Five roles, kept apart on purpose:

- The **proposer** writes new rules. It only ever sees how earlier ideas did on the search prices
  (2018 to 2022). It never sees a held-back result, so it cannot steer toward them.
- The **tester** replays a rule on the search prices, with fees and slippage, and kills the weak ones.
  The **skeptic** then tries to break each survivor on the same prices: doubled costs, each market
  left out in turn, settings 20% shorter and longer. It can reject a rule but never change it.
- The **judge** holds the held-back prices (1 January 2023 to the day the hunter first ran). It gives
  each rule one look, charges fees, needs a Sharpe ratio of at least 1.5, and lowers its verdict for
  every rule it has ever judged: the more looks, the more likely the best one is luck.
- **Paper trading** starts a survivor with its own $10,000 of paper money on the day it passes. Only
  this period is truly unseen. It is ready for you once its paper record has a Sharpe of 1.5 or more
  and under a 1% chance that luck did it, which rarely takes less than half a year.

Nothing here can approve a rule for real money, and nothing here places a real order: Mini Hedge Fund
has no connection to any broker or exchange. ``--approve`` only records your decision.

Everything is written as it happens to ``<data-dir>/hunt/``: ``ideas.jsonl`` (every idea, killed
ones and why included), ``summary.json`` (what the dashboard shows) and ``approvals.jsonl``. Stop it
at any time; it carries on where it was.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import statistics
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .backtest import run_backtest
from .luck import best_of, luck
from .market import DAY, Candle
from .strategies import Signal, VolatilitySized, atr, ema_series, format_price, sma, zscore

PAIRS = {"BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT", "GOLD": "PAXGUSDT"}
DATA_START = int(datetime(2018, 1, 1, tzinfo=timezone.utc).timestamp())
SEARCH_START = int(datetime(2018, 10, 1, tzinfo=timezone.utc).timestamp())  # after the longest warm-up
CUT = int(datetime(2023, 1, 1, tzinfo=timezone.utc).timestamp())  # search prices end, held-back prices start
CAPITAL = 10_000.0

BAR = 1.5  # Sharpe after fees, on held-back prices and on paper
SEARCH_BAR = 1.0  # Sharpe after fees on the search prices, before a rule earns a held-back look
MIN_TRADES = 10  # fewer trades than this over the search prices is too few to judge
LUCK_BAR = 0.05  # the chance a rule with no edge does this well, adjusted for every look, must be under this
RISK_PER_TRADE = 0.02  # most of a rule's own money one trade may lose before its stop: 2%
NOTIONAL_STOP = 3.0  # rules without a trailing stop are charged as if they had one 3 daily ranges away
BRAKE_FROM, BRAKE_TO = 0.10, 0.30  # new positions shrink from full size 10% under the rule's high to a quarter at 30%
STALE_GAP_DAYS = 3  # no new position right after a gap of this many days in the prices (missing or late data)
TOO_FAST_SHARPE = 3.0  # a paper Sharpe above this, and above twice the held-back one, is flagged, not trusted
REVIEW_DAYS = 7  # the weekly review: one changed setting, challenger against champion
PAPER_DAYS = 90  # never ready before this many paper days (PAPER_LUCK rarely allows it in under half a year)
PAPER_GIVE_UP = 730  # a survivor that has not proved itself after this many paper days is dropped
PAPER_LUCK = 0.01  # the paper record alone must be this unlikely for a rule with no edge. It is strict because
# the hunter looks every day: with a Sharpe of 1.5 alone, 39% of worthless rules were ready within 180 days.
# With this it is almost none in 180 days and about 6% in 730
MAX_WINDOW = 250  # longest look-back of any rule, in days (the fund hands strategies 300)

HUNT_DIR = "hunt"
IDEAS_FILE = "ideas.jsonl"
SUMMARY_FILE = "summary.json"
STATE_FILE = "state.json"
APPROVALS_FILE = "approvals.jsonl"
INBOX_DIR = "inbox"


class HuntError(ValueError):
    """A rule the hunter cannot use, or a step it refuses."""


# ----- the rules the proposer can write -----

ENTRIES = {
    "trend": {"fast": (3, 100), "slow": (10, MAX_WINDOW)},
    "breakout": {"days": (5, MAX_WINDOW), "exit_days": (3, 150)},
    "momentum": {"days": (5, MAX_WINDOW), "min_pct": (0, 50)},
    "dip": {"window": (5, 100), "z": (0.5, 3.5)},
}
EXTRAS = {"trend_sma": (0, MAX_WINDOW), "atr_stop": (0, 8), "max_days": (0, 200), "vol_target": (0, 1.5)}
FLOATS = {"z", "atr_stop", "vol_target"}


def validate(spec: dict) -> dict:
    """A clean copy of ``spec``, or HuntError saying what is wrong. Used for every idea, from any source."""
    if not isinstance(spec, dict) or spec.get("entry") not in ENTRIES:
        raise HuntError(f"entry must be one of {', '.join(ENTRIES)}")
    clean = {"entry": spec["entry"]}
    for name, (low, high) in {**ENTRIES[spec["entry"]], **EXTRAS}.items():
        value = spec.get(name, 0 if name in EXTRAS else None)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise HuntError(f"{name} must be a number")
        value = round(float(value), 2) if name in FLOATS else int(value)
        if not low <= value <= high:
            raise HuntError(f"{name} must be between {low} and {high}, got {value}")
        clean[name] = value
    if clean["entry"] == "trend" and clean["fast"] >= clean["slow"]:
        raise HuntError("fast must be shorter than slow")
    if 0 < clean["trend_sma"] < 5:
        raise HuntError("trend_sma must be 0 (off) or at least 5")
    return clean


def fingerprint(spec: dict) -> str:
    return hashlib.sha256(json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]


def family(spec: dict) -> str:
    """Rules with the same entry signal and main settings within about half of each other are one
    family. Only one rule per family gets a look at the held-back prices, so near-copies cannot use
    them up, the way 1,400 looks at mostly 20-to-30-day breakouts did on the first real runs."""
    parts = [spec["entry"]]
    for name in ENTRIES[spec["entry"]]:
        value = spec[name]
        parts.append(f"{name}{round(math.log(value) / math.log(1.5)) if value > 0 else 'z'}")
    return "-".join(parts)


def describe(spec: dict) -> str:
    """The rule in plain words, as the dashboard and the log show it."""
    kind = spec["entry"]
    if kind == "trend":
        words = f"buys when the {spec['fast']}-day average rises above the {spec['slow']}-day one, sells when it drops back"
    elif kind == "breakout":
        words = f"buys above its highest close of {spec['days']} days, sells below its lowest of {spec['exit_days']}"
    elif kind == "momentum":
        words = (f"buys when the price is up more than {spec['min_pct']}% on {spec['days']} days ago, "
                 f"sells when it is below that day's price")
    else:
        words = (f"buys when the price is {spec['z']:g} standard deviations under its {spec['window']}-day "
                 f"average, sells when it is back at the average")
    extras = []
    if spec["trend_sma"]:
        extras.append(f"only buys above the {spec['trend_sma']}-day average")
    if spec["atr_stop"]:
        extras.append(f"sells {spec['atr_stop']:g} average daily ranges under the high")
    if spec["max_days"]:
        extras.append(f"sells after {spec['max_days']} days at most")
    extras.append(f"sizes for {spec['vol_target'] * 100:.0f}% yearly swings" if spec["vol_target"] else "full size")
    return words[0].upper() + words[1:] + "; " + "; ".join(extras) + "."


class Rule(VolatilitySized):
    """One hunted rule, built from a validated spec. Long or flat, daily candles, like the fund's own."""

    timeframe = DAY
    params = {"vol_target": 0.0, "vol_window": 30}

    def __init__(self, spec: dict):
        super().__init__(vol_target=spec["vol_target"])
        self.spec = spec
        self.id = "h-" + fingerprint(spec)
        self.name = "Hunted " + self.id[2:8]
        self.description = describe(spec)

    @property
    def warmup(self) -> int:
        s = self.spec
        lengths = {"trend": [s.get("slow", 0)], "breakout": [s.get("days", 0), s.get("exit_days", 0)],
                   "momentum": [s.get("days", 0)], "dip": [s.get("window", 0)]}[s["entry"]]
        return max(*lengths, s["trend_sma"], 31, 21 if s["atr_stop"] else 0) + 1

    def observe(self, portfolio) -> None:
        equity = portfolio.equity(self.id)
        self._peak = max(getattr(self, "_peak", equity), equity)

    def risk_limit(self, portfolio, symbol, window, size: float) -> float:
        """The same risk wall in every test and on paper: a cap on what one trade can lose, smaller
        positions while the rule is well under its high, and none right after missing prices."""
        if len(window) >= 2 and window[-1].t - window[-2].t >= STALE_GAP_DAYS * DAY:
            return 0.0
        equity = portfolio.equity(self.id)
        self.observe(portfolio)
        fall = 1 - equity / self._peak if self._peak > 0 else 0.0
        if fall > BRAKE_FROM:
            size *= max(0.25, 1 - 0.75 * (fall - BRAKE_FROM) / (BRAKE_TO - BRAKE_FROM))
        rng, close = atr(window, 20), window[-1].c
        slot = portfolio.slot_value(self.id, symbol)
        if rng and close > 0 and slot > 0:
            stop = (self.spec["atr_stop"] or NOTIONAL_STOP) * rng / close
            size = min(size, RISK_PER_TRADE * equity / (stop * slot))
        return max(0.0, size)

    def _state(self, candles):
        """(enter now?, leave now?) by the rule's own entry signal."""
        s, closes = self.spec, [candle.c for candle in candles]
        kind, close = s["entry"], closes[-1]
        if kind == "trend":
            fast, slow = ema_series(closes, s["fast"])[-1], ema_series(closes, s["slow"])[-1]
            return fast > slow, fast < slow
        if kind == "breakout":
            before = closes[:-1]
            return close > max(before[-s["days"]:]), close < min(before[-s["exit_days"]:])
        if kind == "momentum":
            then = closes[-1 - s["days"]]
            return close > then * (1 + s["min_pct"] / 100), close < then
        z = zscore(closes, s["window"])
        return (z is not None and z < -s["z"]), (z is not None and z >= 0)

    def signal(self, candles, in_position):
        if len(candles) < self.warmup:
            return None
        s, close = self.spec, candles[-1].c
        enter, leave = self._state(candles)
        if not in_position:
            if enter and (not s["trend_sma"] or close > sma([c.c for c in candles], s["trend_sma"])):
                return Signal("buy", f"{self.name}: entry signal at {format_price(close)}")
            return None
        if s["atr_stop"]:
            rng = atr(candles, 20)
            if rng and close < in_position.high_since_entry - s["atr_stop"] * rng:
                return Signal("sell", f"{self.name}: {s['atr_stop']:g} daily ranges under its high")
        if s["max_days"] and candles[-1].t + DAY - in_position.opened_at >= s["max_days"] * DAY:
            return Signal("sell", f"{self.name}: held {s['max_days']} days")
        if leave:
            return Signal("sell", f"{self.name}: exit signal at {format_price(close)}")
        return None


# ----- the proposer: sees search results only -----

def _pick(rng: random.Random, name: str, low, high):
    if name in ("trend_sma", "atr_stop", "max_days") and rng.random() < 0.5:
        return 0  # half the rules go without each extra
    if name in FLOATS:
        return round(rng.uniform(max(low, 0.5), high), 1)
    return int(round(math.exp(rng.uniform(math.log(max(low, 1)), math.log(high))))) if high > 20 else rng.randint(low, high)


def random_spec(rng: random.Random) -> dict:
    entry = rng.choice(list(ENTRIES))
    spec = {"entry": entry}
    for name, (low, high) in ENTRIES[entry].items():
        spec[name] = _pick(rng, name, low, high)
    if entry == "trend" and spec["fast"] >= spec["slow"]:
        spec["fast"], spec["slow"] = sorted((spec["fast"], spec["slow"]))
        spec["slow"] = max(spec["slow"], spec["fast"] + 5)
    if entry == "momentum":
        spec["min_pct"] = rng.choice([0, 0, 2, 5, 10, 20])
    for name, (low, high) in EXTRAS.items():
        spec[name] = _pick(rng, name, 5, high) if name != "vol_target" else rng.choice([0, 0.3, 0.4, 0.6, 0.8])
    if 0 < spec["trend_sma"] < 5:
        spec["trend_sma"] = 5
    if spec["atr_stop"] and spec["atr_stop"] < 1:
        spec["atr_stop"] = 1.0
    return validate(spec)


def mutate_one(spec: dict, name: str, rng: random.Random) -> dict | None:
    """``spec`` with only ``name`` changed, by a sixth to a half either way, or None if that is not allowed."""
    low, high = {**ENTRIES[spec["entry"]], **EXTRAS}[name]
    new = dict(spec)
    value = (spec[name] or (high / 4 if name in FLOATS else max(low, 5))) * rng.choice([rng.uniform(0.5, 0.85), rng.uniform(1.15, 1.5)])
    new[name] = min(high, max(low, round(value, 1) if name in FLOATS else int(round(value))))
    try:
        return validate(new) if new != spec else None
    except HuntError:
        return None


def mutate(spec: dict, rng: random.Random) -> dict:
    """A neighbour of ``spec``: one or two settings nudged by up to a third."""
    new = dict(spec)
    names = [n for n in {**ENTRIES[spec["entry"]], **EXTRAS}]
    for name in rng.sample(names, k=min(len(names), rng.choice([1, 2]))):
        low, high = {**ENTRIES[spec["entry"]], **EXTRAS}[name]
        value = new[name] or (high / 4 if name in FLOATS else max(low, 5))
        value *= rng.uniform(0.67, 1.5)
        new[name] = min(high, max(low, round(value, 1) if name in FLOATS else int(round(value))))
    if new["entry"] == "trend" and new["fast"] >= new["slow"]:
        new["slow"] = min(MAX_WINDOW, new["fast"] + 5)
        new["fast"] = min(new["fast"], new["slow"] - 1)
    if 0 < new["trend_sma"] < 5:
        new["trend_sma"] = 5
    return validate(new)


class Proposer:
    """Writes the next idea. Sees only what each earlier idea did on the search prices."""

    def __init__(self, seed: int, inbox: Path | None = None):
        self.rng = random.Random(seed)
        self.inbox = inbox

    def from_inbox(self) -> tuple[dict, str] | None:
        """An idea someone put in ``hunt/inbox/`` as a JSON file (by hand, or from any AI you like)."""
        if not self.inbox or not self.inbox.is_dir():
            return None
        for path in sorted(self.inbox.glob("*.json")):
            done = self.inbox / "done"
            done.mkdir(exist_ok=True)
            target = done / path.name
            try:
                spec = validate(json.loads(path.read_text(encoding="utf-8")))
                path.replace(target)
                return spec, f"inbox: {path.name}"
            except (ValueError, OSError) as exc:
                path.replace(target.with_suffix(".rejected.json"))
                (done / (path.stem + ".why.txt")).write_text(f"Not used: {exc}\n", encoding="utf-8")
        return None

    def propose(self, search_scores: list[tuple[float, dict]], seen: set[str]) -> tuple[dict, str]:
        """``search_scores``: (search Sharpe, spec) of earlier ideas. Never a held-back figure."""
        picked = self.from_inbox()
        if picked and fingerprint(picked[0]) not in seen:
            return picked
        best = [pair for pair in sorted(search_scores, key=lambda pair: pair[0], reverse=True)[:5] if pair[0] > 0]
        for _ in range(200):
            if best and self.rng.random() < 0.3:
                spec, source = mutate(self.rng.choice(best)[1], self.rng), "proposer: a variant of a good search result"
            else:
                spec, source = random_spec(self.rng), "proposer: a new random rule"
            if fingerprint(spec) not in seen:
                return spec, source
        raise HuntError("the proposer could not find a rule it had not tried")


# ----- scoring -----

def sharpe(curve: list[float]) -> float:
    """Yearly Sharpe ratio of a daily equity curve (no risk-free rate), as docs/RESEARCH.md uses."""
    moves = [b / a - 1 for a, b in zip(curve, curve[1:]) if a > 0]
    if len(moves) < 2:
        return 0.0
    spread = statistics.pstdev(moves)
    return statistics.fmean(moves) / spread * math.sqrt(365) if spread > 0 else 0.0


def replay(spec: dict, candles: dict[str, list[Candle]], start: int, fee: float, slippage: float) -> dict | None:
    rule = Rule(spec)
    result = run_backtest(candles, [rule], CAPITAL, fee, slippage, bars=10**9, timeframe=DAY, label="1d",
                          keep_curves=True, start=start)
    if not result:
        return None
    curve = result["sleeve_curves"][rule.id]
    return {"from": result["from"][:10], "to": result["to"][:10], "days": len(curve), "curve": curve,
            "return_pct": round((curve[-1] / CAPITAL - 1) * 100, 2) if curve else 0.0,
            "sharpe": round(sharpe([CAPITAL, *curve]), 2), "trades": result["account"]["trades"],
            "max_drawdown_pct": result["account"]["max_drawdown_pct"]}


def chance_of_luck(curve: list[float]) -> float:
    """How often a rule with no edge does this well. The block bootstrap of docs/RESEARCH.md, which
    keeps fat tails and streaks; when none of its 5,000 draws does as well (a chance under 1 in
    5,000), the normal approximation for a Sharpe ratio over this many days gives the figure."""
    p = luck(curve)
    days = max(1, len(curve) - 1)
    normal = 0.5 * math.erfc(sharpe(curve) * math.sqrt(days / 365) / math.sqrt(2))
    return normal if p == 0 else max(p, normal)


class Tester:
    """Replays a rule on the search prices only (before 2023). It is never handed a later candle."""

    def __init__(self, candles: dict[str, list[Candle]], fee: float, slippage: float):
        self.candles = {s: [c for c in rows if c.t < CUT] for s, rows in candles.items()}
        self.fee, self.slippage = fee, slippage

    def test(self, spec: dict) -> tuple[dict, str | None]:
        result = replay(spec, self.candles, SEARCH_START, self.fee, self.slippage)
        if not result or result["days"] < 365:
            return {"sharpe": 0.0}, "search: not enough prices to replay"
        curve, half = result.pop("curve"), result["days"] // 2
        result["first_half_sharpe"] = round(sharpe([CAPITAL, *curve[:half]]), 2)
        result["second_half_sharpe"] = round(sharpe(curve[half - 1:]), 2)
        if result["trades"] < MIN_TRADES:
            return result, f"search: only {result['trades']} trades, too few to judge"
        if result["sharpe"] < SEARCH_BAR:
            return result, f"search: Sharpe {result['sharpe']:.2f} after fees, under {SEARCH_BAR:.1f}"
        weak = [name for name, key in (("first", "first_half_sharpe"), ("second", "second_half_sharpe"))
                if result[key] <= 0]
        if weak:
            return result, f"search: lost money in the {weak[0]} half of 2018 to 2022"
        return result, None


class Skeptic:
    """Tries to break a rule that passed the tester, on the same search prices, before it may use up a
    held-back look. It can only reject: it never changes the rule."""

    def __init__(self, tester: "Tester"):
        self.candles, self.fee, self.slippage = tester.candles, tester.fee, tester.slippage

    def neighbours(self, spec: dict) -> list[dict]:
        """The rule with each main setting 20% shorter and 20% longer."""
        out = []
        for name, (low, high) in ENTRIES[spec["entry"]].items():
            for factor in (0.8, 1.2):
                new = dict(spec)
                value = spec[name] * factor
                new[name] = min(high, max(low, round(value, 2) if name in FLOATS else int(round(value))))
                try:
                    if new != spec:
                        out.append(validate(new))
                except HuntError:
                    pass
        return out

    def score(self, spec, candles=None, fee=None, slippage=None) -> float:
        result = replay(spec, candles or self.candles, SEARCH_START, fee or self.fee, slippage or self.slippage)
        return result["sharpe"] if result else 0.0

    def attack(self, spec: dict, own: float) -> tuple[dict, str | None]:
        report: dict = {}
        doubled = self.score(spec, fee=self.fee * 2, slippage=self.slippage * 2)
        report["double_costs_sharpe"] = doubled
        if doubled < SEARCH_BAR / 2:
            return report, f"skeptic: Sharpe falls to {doubled:.2f} when fees and slippage double"
        drops = {symbol: self.score(spec, {s: rows for s, rows in self.candles.items() if s != symbol})
                 for symbol in self.candles}
        report["without_one_market"] = drops
        weakest = min(drops, key=drops.get)
        if drops[weakest] <= 0:
            return report, f"skeptic: loses money without {'Gold' if weakest == 'GOLD' else weakest}, so one market carries it"
        near = [self.score(n) for n in self.neighbours(spec)]
        report["neighbours"] = near
        held = sum(1 for value in near if value >= own / 2 and value > 0)
        if near and held < len(near) * 0.75:
            return report, (f"skeptic: only {held} of {len(near)} nearby settings keep half its Sharpe, "
                            "so it looks fitted to these prices")
        return report, None


class Judge:
    """Holds the held-back prices. Gives each rule one look and counts every look it has ever given."""

    def __init__(self, candles: dict[str, list[Candle]], held_back_end: int, fee: float, slippage: float):
        self.candles = {s: [c for c in rows if c.t < held_back_end] for s, rows in candles.items()}
        self.end, self.fee, self.slippage = held_back_end, fee, slippage

    def judge(self, spec: dict, looks: int) -> tuple[dict, str | None]:
        """``looks``: rules judged on these prices so far, this one included."""
        result = replay(spec, self.candles, CUT, self.fee, self.slippage)
        if not result or result["days"] < 180:
            return {"sharpe": 0.0}, "held back: not enough held-back prices yet"
        curve = result.pop("curve")
        p = chance_of_luck([CAPITAL, *curve])
        result["luck_pct"] = round(p * 100, 4)
        result["luck_after_looks_pct"] = round(best_of(p, looks) * 100, 2)
        result["looks"] = looks
        if result["sharpe"] < BAR:
            return result, f"held back: Sharpe {result['sharpe']:.2f} after fees, under {BAR:.1f}"
        if result["luck_after_looks_pct"] >= LUCK_BAR * 100:
            return result, (f"held back: Sharpe {result['sharpe']:.2f}, but after {looks} looks a rule with no "
                            f"edge would do this well {result['luck_after_looks_pct']:.0f}% of the time")
        return result, None


def paper(spec: dict, candles: dict[str, list[Candle]], since: int, fee: float, slippage: float) -> dict:
    """The survivor's own paper money, from the day it passed. Only candles after that day count."""
    days = max((sum(c.t >= since for c in rows) for rows in candles.values()), default=0)
    if days < 2:
        return {"days": days, "return_pct": 0.0, "sharpe": None, "trades": 0}
    result = replay(spec, candles, since, fee, slippage)
    if not result:
        return {"days": 0, "return_pct": 0.0, "sharpe": None, "trades": 0}
    result["luck_pct"] = round(chance_of_luck([CAPITAL, *result.pop("curve")]) * 100, 2)
    return result


# ----- prices -----

def download(symbol: str, since: int = DATA_START, opener=urllib.request.urlopen) -> list[list[float]]:
    """Daily candles from Binance's public data (no key), oldest first, finished days only."""
    rows, t = [], since
    while True:
        url = ("https://data-api.binance.vision/api/v3/klines?limit=1000&interval=1d"
               f"&symbol={PAIRS[symbol]}&startTime={t * 1000}")
        with opener(url, timeout=20) as response:
            page = json.load(response)
        rows += [[row[0] // 1000, *map(float, row[1:6])] for row in page if row[6] < time.time() * 1000]
        if len(page) < 1000:
            return rows
        t = page[-1][0] // 1000 + DAY


def load_prices(folder: Path, fetch=download, now: float | None = None) -> dict[str, list[Candle]]:
    """Every market's daily candles since 2018, kept in ``folder`` and topped up once a day."""
    now = time.time() if now is None else now
    folder.mkdir(parents=True, exist_ok=True)
    out = {}
    for symbol in PAIRS:
        path = folder / f"{PAIRS[symbol]}_1d.json"
        rows = json.loads(path.read_text()) if path.exists() else []
        if not rows or rows[-1][0] + 2 * DAY <= now:
            fresh = fetch(symbol, rows[-1][0] + DAY if rows else DATA_START)
            rows = [r for r in rows if not fresh or r[0] < fresh[0][0]] + fresh
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(rows))
            tmp.replace(path)
        out[symbol] = [Candle(int(r[0]), *r[1:6]) for r in rows]
    return out


# ----- the hunt itself -----

def day_start(t: float) -> int:
    return int(t) - int(t) % DAY


def iso_day(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d")


class Hunt:
    """The log, the counts and the four roles, in ``<data-dir>/hunt``."""

    def __init__(self, data_dir: Path, fee: float, slippage: float, prices=None, clock=time.time):
        self.dir = Path(data_dir) / HUNT_DIR
        self.dir.mkdir(parents=True, exist_ok=True)
        self.fee, self.slippage, self.clock = fee, slippage, clock
        self._prices = prices or (lambda: load_prices(self.dir / "prices", now=self.clock()))
        state_path = self.dir / STATE_FILE
        if state_path.exists():
            self.state = json.loads(state_path.read_text(encoding="utf-8"))
        else:  # the held-back prices end the day the hunter first runs; everything after is unseen
            self.state = {"held_back_end": day_start(self.clock()), "started": iso_day(self.clock())}
            self._write(state_path, json.dumps(self.state, indent=2))
        self.ideas = [json.loads(line) for line in self._lines(IDEAS_FILE)]
        self.candles: dict[str, list[Candle]] = {}
        self.loaded_at = 0.0

    # files

    def _lines(self, name):
        path = self.dir / name
        return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.exists() else []

    def _write(self, path: Path, text: str):
        tmp = path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)

    def _append(self, name: str, entry: dict):
        with open(self.dir / name, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    # roles

    def refresh_prices(self, force: bool = False):
        if force or not self.candles or self.clock() - self.loaded_at > 6 * 3600:
            self.candles = self._prices()
            self.loaded_at = self.clock()
            self.tester = Tester(self.candles, self.fee, self.slippage)
            self.skeptic = Skeptic(self.tester)
            self.judge = Judge(self.candles, self.state["held_back_end"], self.fee, self.slippage)

    def one(self, spec: dict | None = None, source: str | None = None, champion: dict | None = None) -> dict:
        """Propose, test, judge one idea and write it down. Returns its log line.

        With ``champion``, ``spec`` is a challenger from the weekly review: it must pass every gate
        and also beat the champion on the search and held-back prices."""
        self.refresh_prices()
        if spec is None:
            seen = {idea["id"] for idea in self.ideas}
            scores = [(idea["search"].get("sharpe", 0.0), idea["spec"]) for idea in self.ideas if "search" in idea]
            proposer = Proposer(seed=len(self.ideas) + 1, inbox=self.dir / INBOX_DIR)
            spec, source = proposer.propose(scores, seen)
        entry = {"n": len(self.ideas) + 1, "id": fingerprint(spec), "spec": spec, "rule": describe(spec),
                 "source": source, "at": datetime.fromtimestamp(self.clock(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        entry["family"] = family(spec)
        judged = {idea.get("family") or family(idea["spec"]): idea["n"] for idea in self.ideas if "held_back" in idea}
        if champion is None and entry["family"] in judged:
            entry["search"], reason = {}, (f"near-copy: #{judged[entry['family']]} of the same family already had "
                                          "the one look at the held-back prices")
        else:
            entry["search"], reason = self.tester.test(spec)
        if reason is None:
            entry["skeptic"], reason = self.skeptic.attack(spec, entry["search"]["sharpe"])
        if reason is None:
            looks = 1 + sum(1 for idea in self.ideas if "held_back" in idea)
            entry["held_back"], reason = self.judge.judge(spec, looks)
        if reason is None and champion is not None:
            mine, theirs = (entry["search"]["sharpe"], entry["held_back"]["sharpe"]), \
                (champion["search"]["sharpe"], champion["held_back"]["sharpe"])
            if mine[0] <= theirs[0] or mine[1] <= theirs[1]:
                reason = (f"review: passed every gate but did not beat {champion['id'][:6]} on both "
                          f"(search {mine[0]:.2f} against {theirs[0]:.2f}, held back {mine[1]:.2f} against {theirs[1]:.2f})")
            else:
                entry["replaces"] = champion["id"]
        entry["verdict"] = "killed" if reason else "survived"
        entry["why"] = reason or (f"Sharpe {entry['held_back']['sharpe']:.2f} on held-back prices after fees, "
                                  f"{entry['held_back']['luck_after_looks_pct']:.1f}% luck after "
                                  f"{entry['held_back']['looks']} looks")
        if not reason:
            entry["paper_since"] = day_start(self.clock())  # today's candle, still open when it passed, is the first
        self._append(IDEAS_FILE, entry)
        self.ideas.append(entry)
        return entry

    def review_due(self) -> bool:
        return self.clock() - self.state.get("last_review", self.state["held_back_end"]) >= REVIEW_DAYS * DAY

    def review(self) -> dict | None:
        """The weekly review: change one setting of the best living survivor, and let the new version
        fight it. The challenger counts as another try, and a winner starts its paper record from zero."""
        self.refresh_prices()
        self.state["last_review"] = self.clock()
        self._write(self.dir / STATE_FILE, json.dumps(self.state, indent=2))
        living = [s for s in self.survivors() if s["status"] in ("paper", "ready", "approved")]
        if not living:
            return None
        best = max(living, key=lambda s: (s["paper"]["sharpe"] if s["paper"]["sharpe"] is not None else -99,
                                          s["held_back_sharpe"]))
        champion = next(idea for idea in self.ideas if idea["id"] == best["id"])
        names = list({**ENTRIES[champion["spec"]["entry"]], **EXTRAS})
        seen, reviews = {idea["id"] for idea in self.ideas}, sum(1 for i in self.ideas if i.get("replaces") or
                                                                   str(i.get("source", "")).startswith("weekly review"))
        rng = random.Random(len(self.ideas) + 7)
        for attempt in range(len(names) * 4):
            name = names[(reviews + attempt) % len(names)]  # one setting, a different one each week
            spec = mutate_one(champion["spec"], name, rng)
            if spec and fingerprint(spec) not in seen:
                return self.one(spec, f"weekly review: {champion['id'][:6]} with {name} changed", champion)
        return None

    def approvals(self) -> dict[str, dict]:
        return {a["id"]: a for a in (json.loads(line) for line in self._lines(APPROVALS_FILE))}

    def survivors(self) -> list[dict]:
        """Every survivor with its paper result and where it stands."""
        approved, out = self.approvals(), []
        replaced = {idea["replaces"]: idea["id"] for idea in self.ideas if idea.get("replaces")}
        for idea in self.ideas:
            if idea["verdict"] != "survived":
                continue
            closed = {sym: [c for c in rows if c.t + DAY <= self.clock()] for sym, rows in self.candles.items()}
            result = paper(idea["spec"], closed, idea["paper_since"], self.fee, self.slippage) if self.candles \
                else {"days": 0, "return_pct": 0.0, "sharpe": None, "trades": 0}
            days, score = result["days"], result["sharpe"]
            too_fast = (days >= 20 and score is not None and score > TOO_FAST_SHARPE
                        and score > 2 * idea["held_back"]["sharpe"])
            if idea["id"] in replaced:
                status = "replaced"
            elif idea["id"] in approved:
                status = "approved"
            elif too_fast:
                status = "too fast"
            elif (days >= PAPER_DAYS and score is not None and score >= BAR and result["return_pct"] > 0
                  and result.get("luck_pct", 100.0) < PAPER_LUCK * 100):
                status = "ready"
            elif days >= PAPER_GIVE_UP:
                status = "dropped"
            else:
                status = "paper"
            out.append({"id": idea["id"], "n": idea["n"], "rule": idea["rule"], "spec": idea["spec"],
                        "held_back_sharpe": idea["held_back"]["sharpe"], "looks": idea["held_back"]["looks"],
                        "tries": idea["n"], "paper_since": iso_day(idea["paper_since"]), "paper": result,
                        "status": status, "too_fast": too_fast, "approved_at": approved.get(idea["id"], {}).get("at")})
        return out

    def summary(self) -> dict:
        killed = [idea for idea in self.ideas if idea["verdict"] == "killed"]
        reasons: dict[str, int] = {}
        for idea in killed:
            stage = idea["why"].split(":")[0]
            key = "near-copy of a rule already judged" if stage == "near-copy" else \
                "too few trades" if "too few" in idea["why"] else "weak on search prices" if stage == "search" \
                else "broken by the skeptic" if stage == "skeptic" \
                else "lost to the rule it challenged" if stage == "review" \
                else "luck after many looks" if "looks" in idea["why"] else "under the bar on held-back prices"
            reasons[key] = reasons.get(key, 0) + 1
        best = max((idea for idea in self.ideas if "held_back" in idea),
                   key=lambda idea: idea["held_back"].get("sharpe", 0), default=None)
        return {
            "updated": datetime.fromtimestamp(self.clock(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "started": self.state["started"],
            "search_prices": f"{iso_day(SEARCH_START)} to {iso_day(CUT - DAY)}",
            "held_back_prices": f"{iso_day(CUT)} to {iso_day(self.state['held_back_end'] - DAY)}",
            "bar": BAR, "search_bar": SEARCH_BAR, "luck_bar_pct": LUCK_BAR * 100, "paper_days": PAPER_DAYS,
            "tried": len(self.ideas), "killed": len(killed), "survived": len(self.ideas) - len(killed),
            "looks": sum(1 for idea in self.ideas if "held_back" in idea),
            "kill_reasons": dict(sorted(reasons.items(), key=lambda kv: -kv[1])),
            "best_held_back": None if not best else {"rule": best["rule"], "sharpe": best["held_back"]["sharpe"],
                                                     "verdict": best["verdict"]},
            "survivors": self.survivors(),
        }

    def write_summary(self) -> dict:
        summary = self.summary()
        self._write(self.dir / SUMMARY_FILE, json.dumps(summary, indent=2))
        return summary

    def approve(self, idea_id: str) -> dict:
        """Record your approval of a ready survivor. It changes nothing else: no real order is ever placed."""
        self.refresh_prices()
        match = [s for s in self.survivors() if s["id"] == idea_id or s["id"].startswith(idea_id)]
        if len(match) != 1:
            raise HuntError(f"no survivor called {idea_id}" if not match else f"{idea_id} matches more than one survivor")
        survivor = match[0]
        if survivor["status"] == "approved":
            raise HuntError(f"{survivor['id']} was already approved on {survivor['approved_at']}")
        if survivor["status"] != "ready":
            raise HuntError(f"{survivor['id']} is not ready: it needs at least {PAPER_DAYS} paper days, a Sharpe of "
                            f"{BAR} or more after fees and under a {PAPER_LUCK * 100:g}% chance of luck (now "
                            f"{survivor['paper']['days']} days, Sharpe {survivor['paper']['sharpe']}, "
                            f"{survivor['paper'].get('luck_pct', 100)}% chance of luck)")
        entry = {"id": survivor["id"], "at": datetime.fromtimestamp(self.clock(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "spec": survivor["spec"], "paper": {k: survivor["paper"][k] for k in ("days", "return_pct", "sharpe", "luck_pct")},
                 "note": "Approved by the person running this fund. Mini Hedge Fund places no real orders."}
        self._append(APPROVALS_FILE, entry)
        self.write_summary()
        return entry


def run_hunt(data_dir: Path, fee: float, slippage: float, budget: int | None = None, out=print,
             stop=lambda: False, prices=None, clock=time.time) -> dict:
    """``--hunt``: ideas one after another, around the clock, or ``budget`` of them. Returns the summary."""
    hunt = Hunt(data_dir, fee, slippage, prices=prices, clock=clock)
    hunt.refresh_prices(force=True)
    out(f"Strategy hunter: search prices {iso_day(SEARCH_START)} to {iso_day(CUT - DAY)}, held-back prices "
        f"{iso_day(CUT)} to {iso_day(hunt.state['held_back_end'] - DAY)}. {len(hunt.ideas)} ideas tried before.")
    out(f"A rule survives with a Sharpe of {BAR} or more after fees on the held-back prices, adjusted for every "
        f"look. Log: {hunt.dir / IDEAS_FILE}")
    done, last_summary = 0, 0.0
    while (budget is None or done < budget) and not stop():
        entry = (hunt.review() if hunt.review_due() else None) or hunt.one()
        done += 1
        mark = "SURVIVED" if entry["verdict"] == "survived" else "killed"
        out(f"  #{entry['n']:<5} {mark:8} {entry['why']}  |  {entry['rule']}")
        if clock() - last_summary > 60 or entry["verdict"] == "survived":
            hunt.write_summary()
            last_summary = clock()
    summary = hunt.write_summary()
    out(f"Tried {summary['tried']}, killed {summary['killed']}, survived {summary['survived']} "
        f"({summary['looks']} judged on held-back prices).")
    return summary


def read_summary(data_dir: Path) -> dict | None:
    """What the dashboard shows, written by the hunter; None if it never ran here."""
    path = Path(data_dir) / HUNT_DIR / SUMMARY_FILE
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

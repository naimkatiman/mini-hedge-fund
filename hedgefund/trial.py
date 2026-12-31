"""``--try``: test one daily rule against buying and holding, print the answer and exit.

Made for people and for AI agents alike: no server, no browser, no prompts, and ``--json`` for
machines. It runs the strategy lab (``lab.py``) on daily candles, so fees, slippage, the
buy-and-hold yardstick and the two halves are always on.

The honest part is the count of tries. Every set of settings tried on the same prices is written
to ``tries.json`` in the data folder, by ``--try`` and by the dashboard's lab alike, so an agent that
loops through settings in separate runs is told how likely its best one is to be luck after all
of them, not after one.

Exit codes: 0 the rule met the bar, 3 it did not, 1 no prices (or the tries file can't be used),
2 a bad command. The bar: it beat holding after fees over the whole replay and in both halves,
and a rule with no edge would do that well less than 5% of the time, counting every try.
Paper money and past prices only: nothing here can place an order or accepts a broker key.
"""

from __future__ import annotations

import difflib
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .config import Config
from .lab import LIMITS, ROBOTS, WARNING, LabError, count_tries, parse_settings, run_lab
from .market import DAY, SYMBOLS, describe_error
from .strategies import STRATEGIES

EXIT_MET, EXIT_NOT_MET, EXIT_NO_PRICES, EXIT_BAD_INPUT = 0, 3, 1, 2
LUCK_BAR_PCT = 5.0
TRIES_FILE = "tries.json"
EXAMPLES = {"trend1d": "--set fast=10 --set slow=30", "breakout1d": "--set high_days=40 --set low_days=15"}
TRIES_VERSION = 1
KEEP_GROUPS = 40  # robot and market sets remembered at once; the oldest prices are forgotten first
LIVE_SOURCE = "Kraken daily candles, with Coinbase and Binance as backups"
DEMO_SOURCE = "made-up demo prices (synthetic, for trying the tool only)"


class TryLog:
    """Settings tried on one set of daily prices, kept in a file so separate runs add up.

    Grouped by robot, markets and the newest daily candle: new prices start a new count, as they
    do in the dashboard's lab, because the old tries said nothing about them."""

    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / TRIES_FILE

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            return {}  # a damaged count starts again rather than stopping the answer
        if not isinstance(data, dict) or data.get("version") != TRIES_VERSION or not isinstance(data.get("groups"), dict):
            return {}
        return data["groups"]

    def _save(self, groups: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".tries-", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump({"version": TRIES_VERSION, "groups": groups}, out, separators=(",", ":"))
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    @staticmethod
    def group_key(robot_id: str, symbols: list[str], newest: int) -> str:
        return f"{robot_id}|{','.join(sorted(symbols))}|{newest}"

    def count(self, result: dict, symbols: list[str], newest: int) -> dict:
        """``count_tries`` with the tries of every earlier run on these prices; saves this one too."""
        groups = self._load()
        key = self.group_key(result["robot"], symbols, newest)
        stored = groups.pop(key, {})
        tried = {}
        for text, value in stored.items():
            try:
                tried[tuple(tuple(pair) for pair in json.loads(text))] = float(value)
            except (TypeError, ValueError):
                continue
        count_tries(result, tried)
        groups[key] = {json.dumps([list(pair) for pair in settings]): value for settings, value in tried.items()}
        while len(groups) > KEEP_GROUPS:
            groups.pop(next(iter(groups)))
        self._save(groups)
        return result


def parse_set_options(pairs: list[str]) -> dict[str, str]:
    """``["fast=10", "slow=30"]`` to ``{"fast": "10", "slow": "30"}`` (raises LabError)."""
    raw: dict[str, str] = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        key, value = key.strip(), value.strip()
        if not sep or not key or not value:
            raise LabError(f"--set needs name=value, like --set fast=10 (got {pair!r})")
        raw[key] = value
    return raw


def bar_met(result: dict) -> bool:
    periods = result["periods"]
    if len(periods) < 3:
        return False
    beat = all(p["yours"] is not None and p["yours"]["return_pct"] > p["hold_return_pct"] for p in periods)
    return beat and result.get("luck_pct") is not None and result["luck_pct"] < LUCK_BAR_PCT


def bar_words(result: dict, met: bool) -> str:
    if met:
        return ("It met the bar: it beat holding after fees over the whole replay and in both halves, and luck "
                f"explains a result like this less than {LUCK_BAR_PCT:g}% of the time after {result['tries']} "
                "tries. That is a reason to paper trade it, not proof it will make money.")
    periods = result["periods"]
    if len(periods) < 3:
        return "It did not meet the bar: the replay is too short to split into two halves."
    lost = [p["label"].lower() for p in periods if p["yours"] is None or p["yours"]["return_pct"] <= p["hold_return_pct"]]
    if len(lost) == len(periods):
        return "It did not meet the bar: it did not beat holding over the whole replay or in either half."
    if lost:
        where = "over the whole replay" if lost == ["whole replay"] else "in the " + " or the ".join(
            label for label in lost if label != "whole replay")
        if "whole replay" in lost and len(lost) > 1:
            where = "over the whole replay or in the " + " or the ".join(label for label in lost if label != "whole replay")
        return f"It did not meet the bar: it did not beat holding {where}."
    return (f"It did not meet the bar: it beat holding everywhere, but after {result['tries']} "
            f"{'try' if result['tries'] == 1 else 'tries'} luck explains a result like this "
            f"{result.get('luck_pct', 100):g}% of the time (the bar is under {LUCK_BAR_PCT:g}%).")


def next_step(result: dict, met: bool, robot_id: str) -> str:
    if met:
        return ("Run it on prices nobody has seen yet: python fund.py starts the paper fund, which trades "
                f"the usual {robot_id} settings live, or python fund.py --hunt paper trades new rules.")
    return ("Each new setting tried on these prices is counted, so trying many more makes the best one "
            "less convincing, not more. Changing the idea, not the numbers, is the better next step.")


def iso_day(t: int) -> str:
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%d")


def run_try(config: Config, feed, robot_id: str, set_pairs: list[str], as_json: bool, out=print, err=None) -> int:
    err = err or (lambda text: print(text, file=sys.stderr))

    def fail(code: int, message: str, fix: str) -> int:
        if as_json:
            out(json.dumps({"tool": "mini-hedge-fund --try", "version": __version__, "error": message,
                            "fix": fix, "paper_only": True}, indent=2))
        else:
            err(f"{message}\n{fix}")
        return code

    if robot_id not in LIMITS:
        close = difflib.get_close_matches(robot_id, list(LIMITS), n=1)
        hint = f" Did you mean {close[0]}?" if close else ""
        return fail(EXIT_BAD_INPUT, f"There is no daily robot called {robot_id!r}.{hint}",
                    f"Use one of: {robot_names()}. Example: --try trend1d --set fast=10 --set slow=30")
    names = ", ".join(f"{key} ({low:g} to {high:g})" for key, (low, high, *_rest) in LIMITS[robot_id].items())
    example = EXAMPLES[robot_id]
    try:
        raw = parse_set_options(set_pairs)
        for key in raw:
            if key not in LIMITS[robot_id]:
                close = difflib.get_close_matches(key, list(LIMITS[robot_id]), n=1)
                hint = f" Did you mean {close[0]}?" if close else ""
                raise LabError(f"{robot_id} has no setting called {key!r}.{hint}")
        settings = parse_settings(robot_id, raw)
    except LabError as exc:
        text = str(exc)
        text = text if text.endswith((".", "?")) else text + "."
        return fail(EXIT_BAD_INPUT, text[:1].upper() + text[1:] if not text.startswith(robot_id) else text,
                    f"Settings for {robot_id}: {names}. Example: --try {robot_id} {example}")

    candles, skipped = {}, {}
    for symbol in config.symbols:
        try:
            rows = feed.history(symbol, DAY)
        except Exception as exc:  # every source failed for this market; it says which and why
            skipped[symbol] = describe_error(exc)
            continue
        if rows:
            candles[symbol] = rows
        else:
            skipped[symbol] = "no daily candles came back"
    if not candles:
        why = "; ".join(f"{symbol}: {text}" for symbol, text in skipped.items())
        return fail(EXIT_NO_PRICES, f"No daily prices came through, so nothing was tested ({why}).",
                    "Run python fund.py --doctor to see which price source is blocked, or add --demo to try "
                    "the tool on made-up prices. It never switches to made-up prices by itself.")

    symbols = list(candles)
    try:
        # the fund's own robots set the days, as on the dashboard, so both show the same numbers
        result = run_lab(candles, robot_id, settings, config.capital, config.fee, config.slippage, fund=list(STRATEGIES))
    except LabError as exc:
        return fail(EXIT_NO_PRICES, str(exc)[:1].upper() + str(exc)[1:] + ".", "Try again in a minute.")
    newest = max(rows[-1].t for rows in candles.values())
    try:
        TryLog(config.data_dir).count(result, symbols, newest)
    except OSError as exc:
        return fail(EXIT_NO_PRICES, f"Can't keep the count of tries in {config.data_dir / TRIES_FILE} ({exc}).",
                    "Point --data-dir at a folder you can write to. Without the count, the luck figure "
                    "would flatter a rule found by trying many settings.")
    met = bar_met(result)
    code = EXIT_MET if met else EXIT_NOT_MET
    warnings = [WARNING]
    if skipped:
        warnings.append("Left out, because no price source answered: "
                        + "; ".join(f"{symbol} ({text})" for symbol, text in skipped.items()) + ".")
    if config.demo:
        warnings.append("These are made-up demo prices, so the answer says nothing about real markets.")
    changed = {key: value for key, value in result["settings"].items() if result["usual_settings"].get(key) != value}

    if as_json:
        out(json.dumps({
            "tool": "mini-hedge-fund --try",
            "version": __version__,
            "verdict": "met_the_bar" if met else "did_not_meet_the_bar",
            "summary": result["verdict"],
            "bar": bar_words(result, met),
            "rule": {"robot": robot_id, "name": result["name"], "settings": result["settings"],
                     "changed_from_usual": changed, "usual_settings": result["usual_settings"]},
            "numbers": [
                {"period": p["label"], "from": p["from"], "to": p["to"], "span": p["span"],
                 "rule_return_pct": p["yours"]["return_pct"] if p["yours"] else None,
                 "usual_settings_return_pct": p["usual"]["return_pct"] if p["usual"] else None,
                 "holding_return_pct": p["hold_return_pct"],
                 "rule_trades": p["yours"]["trades"] if p["yours"] else 0,
                 "rule_max_drawdown_pct": p["yours"]["max_drawdown_pct"] if p["yours"] else None}
                for p in result["periods"]
            ],
            "tries_on_these_prices": result["tries"],
            "luck_pct": result.get("luck_pct"),
            "luck": result.get("luck_text"),
            "costs": {"fee_pct_per_side": round(config.fee * 100, 3), "slippage_pct_per_side": round(config.slippage * 100, 3)},
            "prices": {"markets": symbols, "source": DEMO_SOURCE if config.demo else LIVE_SOURCE,
                       "last_daily_candle": iso_day(newest), "synthetic": config.demo},
            "warnings": warnings,
            "next_step": next_step(result, met, robot_id),
            "paper_only": True,
        }, indent=2))
        return code

    mode = "DEMO prices" if config.demo else "LIVE prices"
    shown = ", ".join(f"{key}={result['settings'][key]:g}" for key in LIMITS[robot_id])
    out(f"Mini Hedge Fund {__version__}  try  ({mode}, paper money)")
    out(f"  Rule: {result['name']} ({robot_id}), {shown}")
    if not changed:
        out("        These are its usual settings.")
    out(f"  Markets: {', '.join(symbols)}   Daily candles up to {iso_day(newest)} UTC, "
        f"{'made-up' if config.demo else 'from Kraken (Coinbase and Binance as backups)'}")
    out(f"  Costs: {config.fee * 100:.2f}% fee and {config.slippage * 100:.2f}% slippage on every buy and sell")
    out("")
    out(f"  {'':14}{'Rule':>9}{'Usual':>9}{'Holding':>10}")
    for p in result["periods"]:
        yours = f"{p['yours']['return_pct']:+.1f}%" if p["yours"] else "-"
        usual = f"{p['usual']['return_pct']:+.1f}%" if p["usual"] else "-"
        out(f"  {p['label']:14}{yours:>9}{usual:>9}{p['hold_return_pct']:>+9.1f}%   {p['span']}")
    out("")
    out(f"  {result['verdict']}")
    if result.get("luck_text"):
        out(f"  {result['luck_text']}")
    out(f"  {bar_words(result, met)}")
    for warning in warnings[1:]:
        out(f"  {warning}")
    out(f"  {next_step(result, met, robot_id)}")
    out("")
    out(f"  {WARNING}")
    out("Paper money only. Not financial advice.")
    return code


def robot_names() -> str:
    return ", ".join(f"{robot_id} ({ROBOTS[robot_id].name})" for robot_id in LIMITS)


__all__ = ["TryLog", "run_try", "robot_names", "SYMBOLS"]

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

import contextlib
import difflib
import json
import math
import os
import sys
import tempfile
import time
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
TRIES_VERSION = 2
WINDOW_DAYS = 90  # a try counts while its prices are mostly today's replay (it covers about 1.5 years)
MAX_ENTRIES = 5000  # per robot; the oldest tries go first
LOCK_WAIT = 5.0
COMPARABLE_DAYS = 3  # "Best of N" compares only with tries on the same markets and nearly the same prices
LIVE_SOURCE = "Kraken daily candles, with Coinbase and Binance as backups"
DEMO_SOURCE = "made-up demo prices (synthetic, for trying the tool only)"


class TryLog:
    """Every set of settings tried on a robot, kept in a file so separate runs add up.

    A try counts for as long as the prices it saw are mostly the prices of the replay now:
    ``WINDOW_DAYS`` of daily candles, whatever markets it was run on. So a sweep that crosses
    midnight, a re-run of yesterday's winner, or a test on fewer markets is still counted with the
    rest. Counting too many tries only makes the luck figure stricter; counting too few flatters it.
    """

    def __init__(self, data_dir: Path):
        self.path = (Path(data_dir) / TRIES_FILE).resolve()

    @contextlib.contextmanager
    def _locked(self):
        """One writer at a time across processes (two agents, or an agent beside the dashboard).

        An operating-system lock on an open file: it is let go by itself if a run is killed, so
        there is no stale lock to clear. If the lock can't be had within LOCK_WAIT seconds, or the
        lock file can't be opened, it goes on without it: a rare lost try beats a stuck answer."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            handle = open(self.path.with_name(TRIES_FILE + ".lock"), "a+b")
        except OSError:
            yield
            return
        held = False
        try:
            deadline = time.monotonic() + LOCK_WAIT
            while True:
                try:
                    _lock_file(handle)
                    held = True
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        break
                    time.sleep(0.05)
            yield
        finally:
            if held:
                try:
                    _unlock_file(handle)
                except OSError:
                    pass
            handle.close()

    def _load(self) -> tuple[dict, int | None, bool]:
        """The saved tries, when the count last started again (a newest-candle time, or None), and
        whether the file was damaged. Raises OSError when the file exists but can't be read at all."""
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return {}, None, False
        try:
            data = json.loads(raw.decode("utf-8"))
            robots = data["robots"] if data.get("version") == TRIES_VERSION else None
            if not isinstance(robots, dict) or not all(isinstance(v, dict) for v in robots.values()):
                raise ValueError("not a count of tries")
            restarted = _number(data.get("restarted_at"))
            return robots, None if restarted is None else int(restarted), False
        except (ValueError, TypeError, KeyError, AttributeError, UnicodeDecodeError):
            return {}, None, True

    def _save(self, robots: dict, restarted_at: int | None) -> None:
        fd, tmp = tempfile.mkstemp(prefix=".tries-", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump({"version": TRIES_VERSION, "restarted_at": restarted_at, "robots": robots}, out,
                          separators=(",", ":"))
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    @staticmethod
    def entry_key(symbols: list[str], settings: dict) -> str:
        return json.dumps([sorted(symbols), sorted([key, value] for key, value in settings.items())])

    def count(self, result: dict, symbols: list[str], newest: int) -> dict:
        """``count_tries`` with every earlier try still in the window, then this one saved too.

        ``symbols`` are the markets asked for, not only those that answered, so an outage does not
        start a new count. Sets ``result["count_warning"]`` when the count could not be read or kept,
        and on every answer while a count that had to start again is still in the window.
        Raises OSError only when the file exists but can't be read."""
        robot = result["robot"]
        # the window ends at the newest candle, but never later than today, so one run with a wrong
        # or far-ahead candle time can't push every other try out of the count
        since = min(newest, int(time.time()) + DAY) - WINDOW_DAYS * DAY
        warnings = []
        with self._locked():
            robots, restarted_at, damaged = self._load()
            if damaged:
                restarted_at = newest
            entries = robots.get(robot, {})
            mine = self.entry_key(symbols, result["settings"])
            kept, tried = {}, {}
            for text, value in entries.items():
                entry = _entry(value)
                if entry is None or text == mine or entry[0] < since:
                    continue
                kept[text] = [entry[0], entry[1]]
                try:
                    same_markets = json.loads(text)[0] == sorted(symbols)
                except (ValueError, TypeError, IndexError, KeyError):
                    same_markets = False
                # only a try on these markets and nearly these prices can be "better" than this one
                comparable = same_markets and abs(entry[0] - newest) <= COMPARABLE_DAYS * DAY
                tried[("earlier", text)] = entry[1] if comparable else float("-inf")
            count_tries(result, tried)
            kept[mine] = [newest, result["periods"][0]["yours"]["return_pct"]]
            if len(kept) > MAX_ENTRIES:
                kept = dict(sorted(kept.items(), key=lambda item: item[1][0])[-MAX_ENTRIES:])
            robots[robot] = kept
            if restarted_at is not None and restarted_at < since:
                restarted_at = None  # the restart has left the window: every try in it is counted again
            try:
                if damaged:  # keep the damaged file until the new one is written
                    os.replace(self.path, self.path.with_name(TRIES_FILE + ".bad"))
                self._save(robots, restarted_at)
            except OSError as exc:
                warnings.append(f"This try could not be added to the count in {self.path} ({exc}), so the "
                                "next run will count one try too few.")
        if restarted_at is not None:
            warnings.insert(0, f"The count of tries in {self.path} could not be read on "
                               f"{iso_day(restarted_at)} and started again then (the old file is "
                               f"{TRIES_FILE}.bad), so tries before that are missing from the count.")
        if warnings:
            result["count_warning"] = " ".join(warnings)
        return result


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _entry(value) -> tuple[int, float] | None:
    """A stored try as (newest candle time, return), or None for anything else."""
    if not isinstance(value, list) or len(value) < 2:
        return None
    seen, ret = _number(value[0]), _number(value[1])
    return None if seen is None or ret is None else (int(seen), ret)


if os.name == "nt":
    import msvcrt

    def _lock_file(handle) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock_file(handle) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock_file(handle) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock_file(handle) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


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
    tries = result["tries"]
    counted = f"counting {tries} {'try' if tries == 1 else 'tries'}"
    if met:
        return ("It met the bar: it beat holding after fees over the whole replay and in both halves, and a rule "
                f"with no edge would make money like this over the whole replay less than {LUCK_BAR_PCT:g}% of the "
                f"time, {counted}. That is a reason to paper trade it, not proof it will make money.")
    periods = result["periods"]
    if len(periods) < 3:
        return "It did not meet the bar: the replay is too short to split into two halves."
    lost = [p["label"].lower() for p in periods if p["yours"] is None or p["yours"]["return_pct"] <= p["hold_return_pct"]]
    if len(lost) == len(periods):
        return "It did not meet the bar: it did not beat holding over the whole replay or in either half."
    if lost:
        halves = [label for label in lost if label != "whole replay"]
        if "whole replay" in lost:
            where = "over the whole replay" + (" or in the " + " or the ".join(halves) if halves else "")
        else:
            where = "in the " + " or the ".join(halves)
        return f"It did not meet the bar: it did not beat holding {where}."
    return (f"It did not meet the bar: it beat holding everywhere, but a rule with no edge would make money like "
            f"this {result.get('luck_pct', 100):g}% of the time, {counted} (the bar is under {LUCK_BAR_PCT:g}%).")


def next_step(result: dict, met: bool, robot_id: str) -> str:
    if met:
        return ("The fair test is prices nobody has seen yet, and --try can't give that: next month's replay is "
                "still mostly these prices. The paper fund (python fund.py --serve) trades live, but only the usual "
                f"{robot_id} settings for now, so these settings can't be paper traded here yet.")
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
    log = TryLog(config.data_dir)
    try:
        log.count(result, list(config.symbols), newest)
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
    if result.get("count_warning"):
        warnings.append(result["count_warning"])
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
            "tries_counted_in": str(log.path),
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
    out(f"  Tries are counted in {log.path} (every try of {robot_id} in the last {WINDOW_DAYS} days of prices).")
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

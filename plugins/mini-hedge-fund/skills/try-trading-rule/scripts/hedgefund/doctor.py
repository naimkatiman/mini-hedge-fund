"""``--doctor``: check everything a first run needs, and say in plain words what to fix.

Checks Python, the data folder, whether this fund is already running, the dashboard port, the
computer's clock and every price source (with how long each took to answer). Nothing is changed
and no fund is created. Exit code 0 means every market has at least one working price source.
"""

from __future__ import annotations

import json
import socket
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

from . import __version__
from .config import Config
from .market import (BINANCE_KLINES_URL, COINBASE_CANDLES_URL, KRAKEN_TICKER_URL, SWISSQUOTE_URL, SYMBOLS,
                     describe_error, http_get_json)
from .store import FundLock, FundLockedError

KRAKEN_TIME_URL = "https://api.kraken.com/0/public/Time"
BINANCE_TIME_URL = "https://data-api.binance.vision/api/v3/time"
CLOCK_TOLERANCE_SECONDS = 10  # the fund decides when a candle has closed by this computer's clock


class Report:
    def __init__(self, out: Callable[[str], None] = print):
        self.out = out
        self.problems: list[str] = []
        self.checks: list[dict] = []  # the same answers for --json

    def ok(self, label: str, detail: str) -> None:
        self.checks.append({"check": label, "status": "ok", "detail": detail})
        self.out(f"  ok    {label:<18} {detail}")

    def warn(self, label: str, detail: str) -> None:
        self.checks.append({"check": label, "status": "note", "detail": detail})
        self.out(f"  note  {label:<18} {detail}")

    def fail(self, label: str, detail: str, fix: str) -> None:
        self.checks.append({"check": label, "status": "fail", "detail": detail, "fix": fix})
        self.out(f"  FAIL  {label:<18} {detail}")
        self.out(f"        {'':<18} Fix: {fix}")
        self.problems.append(fix)


def _timed(fetch, url):
    start = time.monotonic()
    payload = fetch(url)
    return payload, (time.monotonic() - start) * 1000


def check_python(report: Report) -> None:
    version = "%d.%d.%d" % sys.version_info[:3]
    if sys.version_info >= (3, 10):
        report.ok("Python", version)
    else:
        report.fail("Python", f"{version} is too old", "install Python 3.10 or newer from python.org/downloads")


def check_folder(report: Report, data_dir: Path) -> None:
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=data_dir, prefix=".doctor-", delete=True) as handle:
            handle.write(b"ok")
        report.ok("Data folder", f"{data_dir.resolve()} (writable)")
    except OSError as exc:
        report.fail("Data folder", f"can't write to {data_dir} ({exc.strerror or exc})",
                    "use a folder you own with --data-dir, for example --data-dir ~/mini-hedge-fund-data")


def check_lock(report: Report, data_dir: Path) -> None:
    lock = FundLock(data_dir)
    try:
        lock.acquire()
    except FundLockedError as exc:
        report.warn("Fund", str(exc).split(". Stop it first")[0] + ". That is fine if you meant to leave it on.")
        return
    except OSError:
        return  # the folder check has already said what is wrong
    lock.release()
    db = data_dir / "fund.db"
    if not db.exists():
        report.ok("Fund", "no saved fund yet: a new one starts with $10,000")
        return
    problem = _unreadable(db)
    if problem:
        report.fail("Fund", f"the saved fund can't be read ({problem})",
                    "start a new fund with python fund.py --reset (it asks first), or point --data-dir at another folder")
    else:
        report.ok("Fund", "a saved fund will be resumed")


def _unreadable(db: Path) -> str | None:
    """Why the saved fund can't be read, opened read-only so the check-up changes nothing; None if it reads."""
    try:
        conn = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
        try:
            conn.execute("SELECT value FROM meta LIMIT 1").fetchall()
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        text = str(exc)
        return None if "locked" in text or "no such table" in text else text
    return None


def check_port(report: Report, host: str, port: int) -> None:
    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
            report.ok("Dashboard port", f"{port} is free")
        except OSError:
            report.warn("Dashboard port", f"{port} is busy; the next free port will be used and printed")


def check_clock(report: Report, fetch) -> None:
    for name, url, read in (("Kraken", KRAKEN_TIME_URL, lambda p: float(p["result"]["unixtime"])),
                            ("Binance", BINANCE_TIME_URL, lambda p: float(p["serverTime"]) / 1000)):
        try:
            before = time.time()
            server = read(fetch(url))
            local = (before + time.time()) / 2
        except Exception:
            continue
        drift = local - server
        if abs(drift) <= CLOCK_TOLERANCE_SECONDS:
            report.ok("Clock", f"within {max(1, round(abs(drift)))} s of {name}'s")
        else:
            side = "ahead of" if drift > 0 else "behind"
            report.fail("Clock", f"{abs(drift):.0f} s {side} {name}'s clock",
                        "turn on automatic date and time in your computer's settings")
        return
    report.warn("Clock", "could not compare (no price source answered)")


def check_sources(report: Report, fetch, symbols: list[str]) -> bool:
    """One line per source; True when every market has at least one source that answered."""
    working: dict[str, set[str]] = {symbol: set() for symbol in symbols}

    def probe(name: str, url: str, covers: list[str], check=lambda payload: None) -> None:
        try:
            payload, ms = _timed(fetch, url)
            check(payload)
        except Exception as exc:
            report.warn(name, f"not reachable ({describe_error(exc)})")
            return
        for symbol in covers:
            working[symbol].add(name)
        report.ok(name, f"answered in {ms:.0f} ms")

    def kraken_check(payload):
        if payload.get("error"):
            raise ValueError("; ".join(payload["error"]))

    pairs = ",".join(SYMBOLS[s].kraken_pair for s in symbols)
    probe("Kraken", KRAKEN_TICKER_URL.format(pairs=pairs), symbols, kraken_check)
    probe("Coinbase", COINBASE_CANDLES_URL.format(product="BTC-USD"),
          [s for s in symbols if SYMBOLS[s].coinbase_product])
    probe("Binance", BINANCE_KLINES_URL.format(pair="BTCUSDT", interval="15m", limit=2),
          [s for s in symbols if SYMBOLS[s].binance_pair])
    if "GOLD" in symbols:
        try:
            _, ms = _timed(fetch, SWISSQUOTE_URL)
            report.ok("Swissquote", f"answered in {ms:.0f} ms (gold reference price only)")
        except Exception as exc:
            report.warn("Swissquote", f"not reachable ({describe_error(exc)}); only the gold comparison is missing")

    missing = [symbol for symbol, names in working.items() if not names]
    if missing:
        report.fail("Prices", f"no source answered for {', '.join(missing)}",
                    "check your internet connection; on a work or school network, try another one or a phone "
                    "hotspot. To see the app now without internet: python fund.py --demo")
        return False
    report.ok("Prices", "every market has a working source")
    return True


def run_doctor(config: Config, fetch=http_get_json, out: Callable[[str], None] = print, as_json: bool = False) -> int:
    report = Report((lambda _line: None) if as_json else out)
    report.out("Mini Hedge Fund check-up (changes nothing)")
    check_python(report)
    check_folder(report, config.data_dir)
    check_lock(report, config.data_dir)
    check_port(report, config.host, config.port)
    if config.demo:
        report.ok("Prices", "demo mode: made-up prices, no internet needed")
    else:
        check_clock(report, fetch)
        check_sources(report, fetch, list(config.symbols))
    count = len(report.problems)
    start = "python fund.py" + (" --demo" if config.demo else "")
    if as_json:
        out(json.dumps({
            "tool": "mini-hedge-fund --doctor",
            "version": __version__,
            "verdict": "needs_fixing" if count else "ready",
            "summary": (f"{count} thing{'s' if count != 1 else ''} to fix, then run this again." if count
                        else "Everything is ready."),
            "checks": report.checks,
            "next_step": ("Fix each check marked fail, then run --doctor again." if count else
                          f"Test a rule with {start} --try trend1d --json, or start the dashboard with {start}."),
            "changed_nothing": True,
            "paper_only": True,
        }, indent=2))
        return 1 if count else 0
    out("")
    if count:
        out(f"{count} thing{'s' if count != 1 else ''} to fix, then run this again.")
        return 1
    out(f"Everything is ready. Start it with: {start}")
    return 0

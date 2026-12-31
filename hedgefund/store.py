"""SQLite persistence at <data-dir>/fund.db, so the fund survives restarts.

Each operation opens its own short-lived connection: nothing holds the file open between ticks,
which keeps Windows happy and makes the store safe to use from any thread. ``FundLock`` makes sure
only one process at a time uses a data dir.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterable
from pathlib import Path

from . import __version__
from .market import Candle
from .portfolio import Portfolio, Position, Trade

SCHEMA_VERSION = 1
FULL_DETAIL_SECONDS = 7 * 86_400  # snapshots older than this are thinned
THINNED_BUCKET_SECONDS = 300  # ... to at most one per 5 minutes
MAX_EVENTS = 500

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS positions (
    strategy TEXT NOT NULL, symbol TEXT NOT NULL, qty REAL NOT NULL, avg_entry REAL NOT NULL,
    opened_at REAL NOT NULL, high_since_entry REAL NOT NULL, entry_fees REAL NOT NULL,
    PRIMARY KEY (strategy, symbol));
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY, t REAL NOT NULL, strategy TEXT NOT NULL, symbol TEXT NOT NULL,
    side TEXT NOT NULL, qty REAL NOT NULL, price REAL NOT NULL, fee REAL NOT NULL,
    notional REAL NOT NULL, realized_pnl REAL, reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS snapshots (t REAL NOT NULL, equity REAL NOT NULL, benchmark REAL NOT NULL);
CREATE INDEX IF NOT EXISTS snapshots_by_time ON snapshots (t);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, t REAL NOT NULL, level TEXT NOT NULL, message TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS candles (
    symbol TEXT NOT NULL, t INTEGER NOT NULL, o REAL NOT NULL, h REAL NOT NULL, l REAL NOT NULL,
    c REAL NOT NULL, v REAL NOT NULL, PRIMARY KEY (symbol, t));
CREATE TABLE IF NOT EXISTS strategy_state (
    strategy TEXT NOT NULL, symbol TEXT NOT NULL, last_candle_t INTEGER NOT NULL,
    high_since_entry REAL, PRIMARY KEY (strategy, symbol));
"""

FUND_TABLES = ("meta", "positions", "trades", "snapshots", "events", "strategy_state")
LOCK_NAME = "fund.lock"
LOCK_OFFSET = 4096  # the locked byte lies past the holder note, so others can still read the note


class StoreError(Exception):
    """The saved fund cannot be used (for example, written by a newer version)."""


class FundLockedError(StoreError):
    """Another process is already running this fund."""


class FundLock:
    """An exclusive OS lock on <data-dir>/fund.lock, held for the life of the process.

    The OS drops the lock when the process ends, so a crash never leaves a stale lock behind.
    """

    def __init__(self, data_dir: str | Path):
        self.path = Path(data_dir) / LOCK_NAME
        self._file = None

    def acquire(self) -> None:
        """Take the lock or raise FundLockedError saying who holds it."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = os.fdopen(os.open(self.path, os.O_RDWR | os.O_CREAT), "r+b")
        try:
            _lock(handle)
        except OSError:
            handle.close()
            holder = self._read_note()
            where = f" (dashboard at {holder})" if holder.startswith("http") else ""
            raise FundLockedError(f"This fund is already running{where}. Stop it first, or use another "
                                  f"--data-dir. Data dir: {self.path.parent.resolve()}") from None
        self._file = handle
        self.note("")

    def note(self, text: str) -> None:
        """Record where the holder can be found (its dashboard URL), for a second instance to show."""
        if self._file:
            self._file.seek(0)
            self._file.truncate()
            self._file.write(text.encode("utf-8"))
            self._file.flush()

    def release(self) -> None:
        if self._file:
            _unlock(self._file)
            self._file.close()
            self._file = None

    def _read_note(self) -> str:
        try:
            return self.path.read_bytes()[:LOCK_OFFSET].decode("utf-8", "replace").strip()
        except OSError:
            return ""


if os.name == "nt":
    import msvcrt

    def _lock(handle) -> None:
        handle.seek(LOCK_OFFSET)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(handle) -> None:
        handle.seek(LOCK_OFFSET)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock(handle) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(handle) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@dataclass
class FundRecord:
    """Everything needed to resume a fund."""

    inception: float
    symbols: list[str]
    portfolio: Portfolio
    benchmark_entries: dict[str, float]
    last_candles: dict[tuple[str, str], int]
    snapshots: list[tuple[float, float, float]]
    events: list[tuple[float, str, str]]
    mode: str | None  # "live" or "demo"; None for funds saved before the mode was recorded
    last_prices: dict[str, tuple[float, float]]  # symbol -> (price, time) the fund was last marked at
    spreads: dict[str, list[float]] = field(default_factory=dict)  # symbol -> recent half-spreads, in percent


def thin_snapshots(points: list[tuple[float, float, float]], now: float) -> list[tuple[float, float, float]]:
    """Keep every snapshot from the last 7 days and the first one per 5 minutes before that."""
    cutoff = now - FULL_DETAIL_SECONDS
    kept, seen_buckets = [], set()
    for point in points:
        if point[0] >= cutoff:
            kept.append(point)
            continue
        bucket = int(point[0] // THINNED_BUCKET_SECONDS)
        if bucket not in seen_buckets:
            seen_buckets.add(bucket)
            kept.append(point)
    return kept


def _damaged(exc: Exception) -> bool:
    """A file SQLite can't read as a database, as opposed to a busy or locked one."""
    text = str(exc).lower()
    return "not a database" in text or "malformed" in text or "file is encrypted" in text


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        if row and json.loads(row[0]) > SCHEMA_VERSION:
            raise StoreError(f"{self.path} was saved by a newer version of Mini Hedge Fund; "
                             "upgrade, or use --reset / another --data-dir")

    @contextmanager
    def _connect(self):
        """One connection per operation, committed as a single transaction."""
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            conn.execute("PRAGMA synchronous=NORMAL")  # with WAL: durable enough, far fewer disk syncs
            with conn:
                yield conn
        except sqlite3.DatabaseError as exc:
            if not _damaged(exc):
                raise
            raise StoreError(f"{self.path} is damaged or is not a Mini Hedge Fund save file ({exc}). "
                             "Start a new fund with --reset (it asks first), or use another --data-dir.") from exc
        finally:
            conn.close()

    @staticmethod
    def delete_files(path: str | Path) -> bool:
        """Delete a fund database and its journal files. Returns True if anything was removed."""
        removed = False
        for suffix in ("", "-journal", "-wal", "-shm"):
            candidate = Path(str(path) + suffix)
            if candidate.exists():
                candidate.unlink()
                removed = True
        return removed

    # ----- fund state -----

    def has_fund(self) -> bool:
        with self._connect() as conn:
            return conn.execute("SELECT 1 FROM meta WHERE key = 'inception'").fetchone() is not None

    def load_fund(self) -> FundRecord | None:
        with self._connect() as conn:
            meta = {key: json.loads(value) for key, value in conn.execute("SELECT key, value FROM meta")}
            if "inception" not in meta:
                return None
            positions = [Position(*row) for row in conn.execute(
                "SELECT strategy, symbol, qty, avg_entry, opened_at, high_since_entry, entry_fees FROM positions")]
            trades = [Trade(*row) for row in conn.execute(
                "SELECT id, t, strategy, symbol, side, qty, price, fee, notional, realized_pnl, reason "
                "FROM trades ORDER BY id")]
            last_candles = {(strategy, symbol): t for strategy, symbol, t in conn.execute(
                "SELECT strategy, symbol, last_candle_t FROM strategy_state")}
            snapshots = [tuple(row) for row in conn.execute("SELECT t, equity, benchmark FROM snapshots ORDER BY t")]
            events = [tuple(row) for row in conn.execute(
                "SELECT t, level, message FROM (SELECT * FROM events ORDER BY id DESC LIMIT ?) ORDER BY id",
                (MAX_EVENTS,))]
        return FundRecord(
            inception=meta["inception"],
            symbols=meta["symbols"],
            portfolio=Portfolio.from_dict(meta["portfolio"], positions, trades),
            benchmark_entries=meta.get("benchmark_entries", {}),
            last_candles=last_candles,
            snapshots=snapshots,
            events=events,
            mode=meta.get("mode"),
            last_prices={symbol: (price, t) for symbol, (price, t) in meta.get("last_prices", {}).items()},
            spreads=meta.get("spreads", {}),
        )

    def save(self, *, inception: float, symbols: list[str], portfolio: Portfolio,
             benchmark_entries: dict[str, float], last_candles: dict[tuple[str, str], int],
             new_trades: Iterable[Trade] = (), snapshot: tuple[float, float, float] | None = None,
             events: Iterable[tuple[float, str, str]] = (), mode: str | None = None,
             last_prices: dict[str, tuple[float, float]] | None = None,
             spreads: dict[str, list[float]] | None = None) -> None:
        """Write one tick's changes in a single transaction."""
        meta = {
            "version": __version__, "schema_version": SCHEMA_VERSION, "inception": inception,
            "starting_capital": portfolio.starting_capital, "symbols": symbols,
            "benchmark_entries": benchmark_entries, "portfolio": portfolio.to_dict(),
            "last_prices": {symbol: list(value) for symbol, value in (last_prices or {}).items()},
        }
        if mode:
            meta["mode"] = mode
        if spreads is not None:
            meta["spreads"] = spreads
        with self._connect() as conn:
            conn.executemany("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                             [(key, json.dumps(value)) for key, value in meta.items()])
            conn.execute("DELETE FROM positions")
            conn.executemany("INSERT INTO positions VALUES (?, ?, ?, ?, ?, ?, ?)", [
                (p.strategy, p.symbol, p.qty, p.avg_entry, p.opened_at, p.high_since_entry, p.entry_fees)
                for p in portfolio.positions.values()])
            conn.executemany("INSERT OR REPLACE INTO trades VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [
                (t.id, t.t, t.strategy, t.symbol, t.side, t.qty, t.price, t.fee, t.notional, t.realized_pnl, t.reason)
                for t in new_trades])
            conn.executemany("INSERT OR REPLACE INTO strategy_state VALUES (?, ?, ?, ?)", [
                (strategy, symbol, t, getattr(portfolio.position(strategy, symbol), "high_since_entry", None))
                for (strategy, symbol), t in last_candles.items()])
            conn.executemany("INSERT INTO events (t, level, message) VALUES (?, ?, ?)", list(events))
            if snapshot:
                conn.execute("INSERT INTO snapshots VALUES (?, ?, ?)", snapshot)
                cutoff = snapshot[0] - FULL_DETAIL_SECONDS
                conn.execute(
                    "DELETE FROM snapshots WHERE t < ? AND rowid NOT IN ("
                    " SELECT MIN(rowid) FROM snapshots WHERE t < ? GROUP BY CAST(t / ? AS INTEGER))",
                    (cutoff, cutoff, THINNED_BUCKET_SECONDS))
            conn.execute("DELETE FROM events WHERE id <= (SELECT MAX(id) FROM events) - ?", (MAX_EVENTS,))

    def wipe_fund(self) -> None:
        """Forget the fund but keep cached market candles."""
        with self._connect() as conn:
            for table in FUND_TABLES:
                conn.execute(f"DELETE FROM {table}")

    def all_trades(self) -> list[Trade]:
        with self._connect() as conn:
            return [Trade(*row) for row in conn.execute(
                "SELECT id, t, strategy, symbol, side, qty, price, fee, notional, realized_pnl, reason "
                "FROM trades ORDER BY id")]

    # ----- market data cache -----

    def save_candles(self, symbol: str, candles: list[Candle]) -> None:
        with self._connect() as conn:
            conn.executemany("INSERT OR REPLACE INTO candles VALUES (?, ?, ?, ?, ?, ?, ?)",
                             [(symbol, c.t, c.o, c.h, c.l, c.c, c.v) for c in candles])

    def load_candles(self, symbol: str, limit: int) -> list[Candle]:
        """The newest ``limit`` candles for a symbol, oldest first."""
        with self._connect() as conn:
            rows = conn.execute("SELECT t, o, h, l, c, v FROM candles WHERE symbol = ? ORDER BY t DESC LIMIT ?",
                                (symbol, limit)).fetchall()
        return [Candle(int(row[0]), *row[1:]) for row in reversed(rows)]

    def prune_candles(self, before_t: float) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM candles WHERE t < ?", (before_t,))

"""The engine: polls the feed, trades newly closed candles, saves the fund, publishes state.

Public surface (used by fund.py and server.py): ``tick()``, ``start()``, ``stop()``,
``snapshot()``, ``subscribe()``, ``unsubscribe(q)`` and ``reset()``.
"""

from __future__ import annotations

import bisect
import copy
import queue
import threading
import time
from collections import deque
from pathlib import Path

from . import __version__
from .backtest import BACKTEST_BARS, LOOKBACK, catch_up, run_backtest, trade_closed_candle
from .config import Config
from .market import (DAY, HISTORY_TIMEFRAMES, SOURCE_LABELS, TIMEFRAME, Candle, DemoFeed, FeedError, Quote, Reference,
                     describe_error)
from .robustness import ALL_BARS, REFRESH_SECONDS, RETRY_SECONDS, long_replays, robustness_state, span_words
from .portfolio import (Benchmark, Portfolio, Trade, downsample, iso, max_drawdown_pct, pct_change, sharpe_ratio,
                        versus_replay)
from .spread import SpreadLog
from .store import Store, StoreError, thin_snapshots
from .strategies import CLASSIC, STRATEGIES, Strategy

CANDLE_MEMORY = 1000  # closed candles kept in memory per symbol
CANDLE_RETENTION_SECONDS = 90 * 86_400
CANDLE_REFRESH_TRIES = 3  # per 15-minute bucket, while the newest closed candle is missing
OUTDATED = ("this fund trades the original 15-minute robots. From 2024 to 2026, fees took nearly all of their "
            "money. Run with --reset to wipe it and start one with the daily robots.")
SLOW_CANDLE_RETRY_SECONDS = 5 * 60  # while a new daily candle has not been published, or its download failed
MAX_SLOW_LAG = 1  # a daily page may miss the newest day for a while after midnight, never more
MAX_CATCH_UP_CANDLES = 4  # closed candles that arrive late are still evaluated, up to one hour's worth
MAX_BACKOFF_SECONDS = 300
QUOTE_STALE_SECONDS = 3600
QUOTE_MAX_AGE_SECONDS = 2 * TIMEFRAME  # an older quote is never traded on or used to value the fund
DAY_CHANGE_TOLERANCE_SECONDS = 3600  # how far from exactly 24h ago the base snapshot may be
SUBSCRIBER_QUEUE_SIZE = 5
STATE_TRADES = 100
STATE_EVENTS = 50
MEMORY_EVENTS = 200
CURVE_POINTS = 500
SPARKLINE_POINTS = 96


def money(value: float) -> str:
    return f"${value:,.2f}"


def describe_age(seconds: float) -> str:
    """'35m' or '2h 15m'."""
    minutes = int(seconds // 60)
    return f"{minutes}m" if minutes < 60 else f"{minutes // 60}h {minutes % 60}m"


def describe_trade(trade: Trade) -> str:
    """'bought 0.021 BTC: <reason>' or 'sold 0.021 BTC (+$12.30): <reason>'."""
    if trade.side == "buy":
        return f"bought {trade.qty:.6g} {trade.symbol}: {trade.reason}"
    sign = "+" if trade.realized_pnl >= 0 else "-"
    return f"sold {trade.qty:.6g} {trade.symbol} ({sign}{money(abs(trade.realized_pnl))}): {trade.reason}"


def _round_indicator(value: float | None) -> float | None:
    if value is None:
        return None
    return round(value, 2) if abs(value) >= 10 else round(value, 4)


class Engine:
    """Owns one paper fund. Thread-safe: the loop thread ticks, any thread may read or reset."""

    def __init__(self, config: Config, feed, store: Store, strategies: list[Strategy] | None = None,
                 clock=time.time, monotonic=time.monotonic):
        self.config = config
        self.feed = feed
        self.store = store
        self.mode = "demo" if config.demo else "live"
        self._new_fund_strategies = list(STRATEGIES if strategies is None else strategies)
        # A saved fund may still trade the original robots; a new one never gets them by default.
        self._all_strategies = self._new_fund_strategies + ([] if strategies is not None else list(CLASSIC))
        self._clock = clock
        self._monotonic = monotonic  # schedules polls, so a clock change cannot stall them
        self._lock = threading.RLock()  # fund state and the published state
        self._tick_lock = threading.Lock()  # one tick at a time
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._subscribers: list[queue.Queue] = []

        self._candles: dict[str, list[Candle]] = {}
        self._candle_refresh: dict[str, tuple[int, int]] = {}  # symbol -> (bucket, tries)
        self._candle_errors: dict[str, str] = {}
        self._slow: dict[tuple[str, int], list[Candle]] = {}  # (symbol, seconds) -> daily candles
        self._slow_retry_at: dict[tuple[str, int], float] = {}
        self._slow_errors: dict[tuple[str, int], str] = {}
        self._quotes: dict[str, Quote] = {}
        self._quote_errors: dict[str, str] = {}
        self._marked_at: dict[str, float] = {}  # when each price the fund is valued at was quoted
        self._restored: set[str] = set()  # prices loaded from the saved fund, not yet refreshed
        self._references: dict[str, Reference] = {}
        self._reference_errors: dict[str, str] = {}
        self._backtest: dict | None = None
        self._fast_replay: dict | None = None  # the same rules on 15-minute candles, for "Does it hold up?"
        self._backtest_key: tuple | None = None
        self._backtest_at = 0.0
        self._fast_key: tuple | None = None
        self._fast_at = 0.0
        self._long_rows: list[dict] = []  # 1h, 4h and 1d replays, from their own thread
        self._long_errors: dict[str, str] = {}
        self._long_at: float | None = None
        self._long_thread: threading.Thread | None = None
        self._long_wake = threading.Event()
        self._lab_candles: tuple[float, dict] | None = None  # daily candles fetched for the lab
        self._lab_tries: dict = {}  # settings tried in the lab on the current daily prices, per robot  # set by reset() to recompute straight away

        self._status = "starting"
        self._message = "Loading market data"
        self._failures = 0
        self._last_update: float | None = None
        self._last_good_update: float | None = None  # last poll that got at least one fresh price
        self._next_update: float | None = None
        self._poll_deadline: float | None = None  # monotonic time of the next poll
        self._status_key: tuple | None = None
        self._save_error: str | None = None

        self._events: deque = deque(maxlen=MEMORY_EVENTS)
        self._pending_events: list[tuple[float, str, str]] = []  # written by the next save
        self._unsaved_trades: list[Trade] = []
        self._spreads = SpreadLog()  # measured bid-ask half-spreads, kept across resets
        self._load_or_create_fund()
        for symbol in self.symbols:  # demo candles are regenerated, never cached beside real ones
            self._candles[symbol] = self.store.load_candles(symbol, CANDLE_MEMORY) if self.mode == "live" else []
        self._state = self._build_state(self._clock())

    # ----- fund lifecycle -----

    def _load_or_create_fund(self) -> None:
        record = self.store.load_fund()
        if record is None:
            self._create_fund(self._clock(), list(self.config.symbols), self.config.capital)
            self.resumed = False
            return
        if record.mode and record.mode != self.mode:
            raise StoreError(f"{self.store.path.parent.resolve()} holds a {record.mode.upper()} fund, and this is a "
                             f"{self.mode.upper()} run. Use another --data-dir to keep them apart, or --reset to "
                             "wipe the saved fund.")
        self.resumed = True
        self.symbols = record.symbols
        self.portfolio = record.portfolio
        self.inception = record.inception
        self.benchmark = Benchmark(self.portfolio.starting_capital, self.symbols, self.portfolio.fee,
                                   self.portfolio.slippage, record.benchmark_entries)
        self._last_candles = dict(record.last_candles)
        self._series = list(record.snapshots)
        self._events.extend(record.events)
        self._restore_prices(record.last_prices)
        self._spreads = SpreadLog(record.spreads)
        self.strategies = [s for s in self._all_strategies if s.id in self.portfolio.sleeves]
        now = self._clock()
        if self.config.symbols != self.symbols:
            self._log(now, "warning", f"This saved fund trades {','.join(self.symbols)}; --symbols is ignored. "
                                      "Use --reset to change markets.")
        missing = [s.name for s in self._new_fund_strategies if s.id not in self.portfolio.sleeves]
        if self._outdated():
            self._log(now, "warning", OUTDATED)
        elif missing:
            self._log(now, "warning", f"{', '.join(missing)} is not part of this saved fund; use --reset to add it.")
        self._log(now, "info", self.startup_message().splitlines()[0])
        self._save(now)

    def _restore_prices(self, last_prices: dict[str, tuple[float, float]]) -> None:
        """Value the resumed fund at its saved prices (shown as stale) until fresh quotes arrive."""
        prices = {symbol: value for symbol, value in last_prices.items() if symbol in self.symbols}
        self.portfolio.mark({symbol: price for symbol, (price, _) in prices.items()})
        for symbol, (price, t) in prices.items():
            self._quotes[symbol] = Quote(price=price, open=None, t=t)
            self._marked_at[symbol] = t
        self._restored = set(prices)
        self._last_good_update = max((t for _, t in prices.values()), default=None)

    def _create_fund(self, now: float, symbols: list[str], capital: float) -> None:
        self.symbols = symbols
        self.strategies = list(self._new_fund_strategies)
        self.portfolio = Portfolio(capital, [s.id for s in self.strategies], symbols,
                                   self.config.fee, self.config.slippage)
        self.benchmark = Benchmark(capital, symbols, self.config.fee, self.config.slippage)
        self.inception = now
        self._last_candles: dict[tuple[str, str], int] = {}
        self._series: list[tuple[float, float, float]] = []
        self._log(now, "info", f"Fund created with {money(capital)} paper money")
        self._save(now)

    def _last_equity(self) -> float:
        return self._series[-1][1] if self._series else self.portfolio.equity()

    def _outdated(self) -> bool:
        """True for a saved fund that still trades the original robots while newer ones exist."""
        have = {s.id for s in self.strategies}
        return bool(have & {s.id for s in CLASSIC}) and any(s.id not in have for s in self._new_fund_strategies)

    def startup_message(self) -> str:
        """'Resumed fund from 2026-12-18, equity $10,231.40' or the creation notice."""
        if self.resumed:
            started = time.strftime("%Y-%m-%d", time.localtime(self.inception))  # the user's calendar day
            note = f"\n  Note:      {OUTDATED}" if self._outdated() else ""
            return f"Resumed fund from {started}, equity {money(self._last_equity())}{note}"
        return f"Created a new fund with {money(self.portfolio.starting_capital)} paper money"

    def reset(self) -> None:
        """Wipe the fund and start again in place (market data is kept)."""
        with self._lock:
            now = self._clock()
            robots = {s.id for s in self.strategies}
            self.store.wipe_fund()
            self._events.clear()
            self._pending_events.clear()
            self._unsaved_trades.clear()
            self.resumed = False
            self._create_fund(now, list(self.config.symbols), self.config.capital)
            self._log(now, "info", "Fund reset: starting again from scratch")
            fresh = {symbol: quote for symbol, quote in self._quotes.items()
                     if symbol in self.symbols and symbol not in self._restored
                     and now - quote.t <= QUOTE_MAX_AGE_SECONDS}
            prices = {symbol: quote.price for symbol, quote in fresh.items()}
            if prices:
                self.portfolio.mark(prices)
                self._marked_at = {symbol: quote.t for symbol, quote in fresh.items()}
                self.benchmark.ensure_entries(self.portfolio.prices)
                self._series.append((now, self.portfolio.equity(), self.benchmark.value(self.portfolio.prices)))
            self._save(now, snapshot=self._series[-1] if self._series else None)
            self._long_rows, self._long_errors, self._long_at = [], {}, None  # strategies may have changed
            if {s.id for s in self.strategies} != robots:  # that replay was about the old robots
                self._backtest = self._backtest_key = self._fast_replay = self._fast_key = None
            self._state = self._build_state(now)
            state = self._state
        self._publish(state)
        self._long_wake.set()

    # ----- the poll -----

    def tick(self) -> dict:
        """Run one poll: fetch, trade newly closed candles, save, publish. Returns the new state."""
        with self._tick_lock:
            now = self._clock()
            fetched = self._fetch(now)
            with self._lock:
                self._merge_candles(fetched["candles"], fetched["candle_errors"])
                self._slow.update(fetched["slow"])
                self._slow_errors = fetched["slow_errors"]
            self._maybe_backtest(now)
            with self._lock:
                self._apply(now, fetched)
                self._state = self._build_state(now)
                state = self._state
            self._publish(state)
            return copy.deepcopy(state)

    def _fetch(self, now: float) -> dict:
        """All network work, done without holding the state lock."""
        symbols = list(self.symbols)
        try:
            quotes, quote_errors = self.feed.quotes(symbols)
        except Exception as exc:
            quotes, quote_errors = {}, {symbol: describe_error(exc) for symbol in symbols}
        candles, candle_errors = {}, {}
        for symbol in symbols:
            if not self._needs_candles(symbol, now):
                continue
            try:
                candles[symbol] = self.feed.candles(symbol)
                if self.mode == "live":
                    self.store.save_candles(symbol, candles[symbol])
            except Exception as exc:
                candle_errors[symbol] = describe_error(exc)
        slow, slow_errors = self._fetch_slow(symbols, now)
        references, reference_errors = {}, {}
        for symbol in symbols:
            try:
                reference = self.feed.reference(symbol)
            except Exception as exc:
                reference_errors[symbol] = describe_error(exc)
                continue
            if reference is not None:
                references[symbol] = reference
        return {"quotes": quotes, "quote_errors": quote_errors, "candles": candles,
                "candle_errors": candle_errors, "slow": slow, "slow_errors": slow_errors, "references": references,
                "reference_errors": reference_errors, "feed_events": self.feed.drain_events()}

    def _slow_timeframes(self) -> list[int]:
        return sorted({s.timeframe for s in self.strategies if s.timeframe != TIMEFRAME})

    def _fetch_slow(self, symbols: list[str], now: float) -> tuple[dict, dict]:
        """Daily candles for the daily strategies: once a day, and every few minutes while one is due."""
        fetched, errors = {}, {}
        for seconds in self._slow_timeframes():
            for symbol in symbols:
                key, have = (symbol, seconds), self._slow.get((symbol, seconds))
                if have and have[-1].t >= (int(now // seconds) - 1) * seconds:
                    continue  # already holds the newest finished candle
                if now < self._slow_retry_at.get(key, 0):
                    if key in self._slow_errors:
                        errors[key] = self._slow_errors[key]
                    continue
                self._slow_retry_at[key] = now + SLOW_CANDLE_RETRY_SECONDS
                try:
                    candles = self.feed.history(symbol, seconds)
                    if not candles:
                        raise FeedError("no candles")
                    if candles[-1].t < (int(now // seconds) - 1 - MAX_SLOW_LAG) * seconds:
                        raise FeedError("daily candles are out of date")
                    if not have or candles[-1].t >= have[-1].t:  # never go back to an older page
                        fetched[key] = candles
                except Exception as exc:
                    errors[key] = describe_error(exc)
        return fetched, errors

    def _candles_for(self, symbol: str, timeframe: int) -> list[Candle]:
        return self._candles.get(symbol, []) if timeframe == TIMEFRAME else self._slow.get((symbol, timeframe), [])

    def _needs_candles(self, symbol: str, now: float) -> bool:
        """Fetch once per 15-minute bucket; retry every poll after an error, and a few times
        while the newest closed candle has not been published yet."""
        bucket = int(now // TIMEFRAME)
        last_bucket, tries = self._candle_refresh.get(symbol, (None, 0))
        if last_bucket != bucket:
            tries = 0
        have = self._candles.get(symbol)
        behind = not have or have[-1].t < (bucket - 1) * TIMEFRAME
        if tries == 0 or symbol in self._candle_errors or (behind and tries < CANDLE_REFRESH_TRIES):
            self._candle_refresh[symbol] = (bucket, tries + 1)
            return True
        return False

    def _merge_candles(self, fetched: dict[str, list[Candle]], errors: dict[str, str]) -> None:
        for symbol, candles in fetched.items():
            merged = {candle.t: candle for candle in self._candles.get(symbol, [])}
            merged.update((candle.t, candle) for candle in candles)
            self._candles[symbol] = [merged[t] for t in sorted(merged)][-CANDLE_MEMORY:]
            self._candle_errors.pop(symbol, None)
        self._candle_errors.update(errors)

    def _maybe_backtest(self, now: float) -> None:
        """Re-run the replay when new candles arrive, at most once per 15 minutes.

        It uses the candles the fund trades on: about 7 days of 15-minute candles, or every daily
        candle the feed offers (about 1.5 years) for the daily strategies."""
        strategies, main = self.strategies, self._main_timeframe()
        if main != TIMEFRAME:
            self._maybe_fast_replay(strategies, now)
        key = self._newest_candles(main)
        if not key or key == self._backtest_key:
            return
        if self._backtest is not None and now - self._backtest_at < TIMEFRAME:
            return
        result = self._replay([s for s in strategies if s.timeframe == main], main)
        for seconds in {s.timeframe for s in strategies} - {main}:  # a mixed fund: add the others' own results
            other = self._replay([s for s in strategies if s.timeframe == seconds], seconds)
            if result and other:
                result["strategies"] += other["strategies"]
        self.store.prune_candles(now - CANDLE_RETENTION_SECONDS)
        with self._lock:
            if self.strategies is not strategies:
                return  # the fund was reset meanwhile: this result is about the old robots
            first = self._backtest is None
            self._backtest, self._backtest_key, self._backtest_at = result, key, now
            if result and first:
                span = span_words(result["bars"] * main)
                self._log(now, "info", f"Replay of the last {span} finished: fund {result['account']['return_pct']:+.2f}% "
                                       f"vs buy-and-hold {result['benchmark_return_pct']:+.2f}%")

    def _maybe_fast_replay(self, strategies: list[Strategy], now: float) -> None:
        """The 15-minute row of "Does it hold up?" for a daily fund, on its own 15-minute clock."""
        key = self._newest_candles(TIMEFRAME)
        if not key or key == self._fast_key or (self._fast_replay is not None and now - self._fast_at < TIMEFRAME):
            return
        result = self._replay(strategies, TIMEFRAME)
        with self._lock:
            if self.strategies is strategies:
                self._fast_replay, self._fast_key, self._fast_at = result, key, now

    def _newest_candles(self, seconds: int) -> tuple:
        return tuple((symbol, seconds, candles[-1].t) for symbol in self.symbols
                     for candles in [self._candles_for(symbol, seconds)] if candles)

    def _main_timeframe(self) -> int:
        """The candle size most of the fund trades on (the slowest, on a tie)."""
        sizes = [s.timeframe for s in self.strategies] or [TIMEFRAME]
        return max(set(sizes), key=lambda seconds: (sizes.count(seconds), seconds))

    # ----- the strategy lab -----

    def lab(self, robot_id: str, raw_settings: dict[str, str]) -> dict:
        """Replay a daily robot with other settings beside its usual ones (raises LabError).

        Uses the daily candles the fund already holds; a fund on the 15-minute robots fetches them
        once an hour. Read-only: the paper fund is never touched."""
        from .lab import LabError, count_tries, parse_settings, run_lab
        from .trial import TryLog

        settings = parse_settings(robot_id, raw_settings)
        now = self._clock()
        with self._lock:
            symbols = list(self.symbols)
            capital, fee, slippage = self.portfolio.starting_capital, self.portfolio.fee, self.portfolio.slippage
            strategies = list(self.strategies)
            candles = {s: list(self._slow.get((s, DAY), [])) for s in symbols}
        if not any(candles.values()):
            cached = self._lab_candles
            if not cached or now - cached[0] > 3600:
                fetched = {}
                for symbol in symbols:
                    try:
                        fetched[symbol] = self.feed.history(symbol, DAY)
                    except Exception:
                        continue
                if not fetched:
                    raise LabError("can't download daily candles right now; check the price sources with --doctor")
                self._lab_candles = cached = (now, fetched)
            candles = cached[1]
        result = run_lab(candles, robot_id, settings, capital, fee, slippage, fund=strategies)
        newest = max((rows[-1].t for rows in candles.values() if rows), default=0)
        with self._lock:  # one count with --try: tries.json in the data folder, so every way of trying adds up
            try:
                TryLog(self.config.data_dir).count(result, symbols, newest)
            except OSError as exc:  # the file can't be read: count this session's tries, and say so
                if self._lab_tries.get("day") != newest:
                    self._lab_tries = {"day": newest}
                count_tries(result, self._lab_tries.setdefault(robot_id, {}))
                result["count_warning"] = f"Earlier tries could not be read ({exc}), so only this session's are counted."
        if result.get("count_warning") and result.get("luck_text"):
            result["luck_text"] += " " + result["count_warning"]
        return result

    def _replay(self, strategies: list[Strategy], seconds: int) -> dict | None:
        candles = {symbol: list(self._candles_for(symbol, seconds)) for symbol in self.symbols}
        label = next((name for name, size in HISTORY_TIMEFRAMES.items() if size == seconds), "15m")
        return run_backtest(candles, strategies, self.portfolio.starting_capital, self.portfolio.fee,
                            self.portfolio.slippage, bars=BACKTEST_BARS if seconds == TIMEFRAME else ALL_BARS,
                            timeframe=seconds, label=label)

    def _apply(self, now: float, fetched: dict) -> None:
        for level, message in fetched["feed_events"]:
            self._log(now, level, message)
        quotes = {s: q for s, q in fetched["quotes"].items() if s in self.symbols}
        self._quotes.update(quotes)
        self._quote_errors = {s: e for s, e in fetched["quote_errors"].items() if s in self.symbols}
        self._references.update(fetched["references"])
        self._reference_errors = fetched["reference_errors"]

        prices = {}  # only fresh quotes value the fund or trade; an old one is reported as stale
        for symbol, quote in quotes.items():
            age = now - quote.t
            if age > QUOTE_MAX_AGE_SECONDS:
                source = SOURCE_LABELS.get(self.feed.source(symbol), "The")
                self._quote_errors[symbol] = f"{source} price is {describe_age(age)} old"
            else:
                prices[symbol] = quote.price
                self._marked_at[symbol] = quote.t
                self._spreads.add(symbol, quote.bid, quote.ask)
        self._restored -= set(prices)
        if prices:
            self._last_good_update = now
        self.portfolio.mark(prices)
        self.benchmark.ensure_entries(self.portfolio.prices)
        new_trades = []
        for symbol in self.symbols:
            if symbol in prices:  # never trade on a price we could not refresh
                new_trades += self._trade_symbol(symbol, prices[symbol], now)

        self._update_status(now)
        snapshot = None
        if self._status != "error" and self.portfolio.prices:
            snapshot = (now, self.portfolio.equity(), self.benchmark.value(self.portfolio.prices))
            self._series = thin_snapshots(self._series + [snapshot], now)
        self._unsaved_trades += new_trades
        self._save(now, snapshot)
        if self._save_error and self._status != "error":
            self._status, self._message = "degraded", f"Could not save the fund: {self._save_error}"

    def _trade_symbol(self, symbol: str, price: float, now: float) -> list[Trade]:
        """Show each strategy the closed candles it has not seen yet, oldest first, filling at ``price``.

        Several unseen candles (a late or missed candle fetch, or an hourly ``--once`` job) are all
        evaluated, so a crossover on a candle that arrived late is not lost. More than an hour's worth
        (the fund was off) are skipped with a warning and only the newest is evaluated.
        """
        trades, skipped = [], 0
        for strategy in self.strategies:
            candles = self._candles_for(symbol, strategy.timeframe)
            if not candles:
                continue
            newest = candles[-1].t
            seen = self._last_candles.get((strategy.id, symbol), -1)
            unseen = [index for index, candle in enumerate(candles) if candle.t > seen]
            if not unseen:
                continue
            if strategy.timeframe >= DAY and (seen < 0 or len(unseen) > 1):
                # Go straight to where the rule stands now: buying and selling old days at one price only pays fees.
                try:
                    trades += catch_up(self.portfolio, strategy, symbol, candles, price, now)
                except Exception as exc:  # a buggy strategy must not stop the fund
                    self._log(now, "error", f"Strategy error on {symbol}: {type(exc).__name__}: {exc}")
                self._last_candles[(strategy.id, symbol)] = newest
                continue
            if seen < 0 or len(unseen) > MAX_CATCH_UP_CANDLES:
                if seen >= 0:
                    skipped = max(skipped, len(unseen) - 1)
                position = self.portfolio.position(strategy.id, symbol)
                if position:
                    position.high_since_entry = max([position.high_since_entry] + [candles[i].c for i in unseen])
                unseen = unseen[-1:]
            try:
                for index in unseen:
                    trades += trade_closed_candle(self.portfolio, [strategy], symbol, candles[:index + 1], price, now)
            except Exception as exc:  # a buggy strategy must not stop the fund
                self._log(now, "error", f"Strategy error on {symbol}: {type(exc).__name__}: {exc}")
            self._last_candles[(strategy.id, symbol)] = newest
        if skipped:
            self._log(now, "warning", f"Skipped {skipped} older {symbol} candles (the fund was off or the feed "
                                      "was more than an hour late); trading carries on from the newest candle")
        names = {s.id: s.name for s in self.strategies}
        for trade in trades:
            self._log(now, "info", f"{names[trade.strategy]} {describe_trade(trade)}")
        return trades

    def _update_status(self, now: float) -> None:
        failed = [s for s in self.symbols if s in self._quote_errors]
        slow = {symbol: error for (symbol, _), error in self._slow_errors.items()}
        impaired = failed + [s for s in self.symbols if s not in failed and (s in self._candle_errors or s in slow)]
        if self.symbols and len(failed) == len(self.symbols):
            self._failures += 1
            delay = self._retry_delay()
            reasons = [self._quote_errors[symbol] for symbol in failed]
            self._status = "error"
            if all("can't connect" in reason for reason in reasons):
                self._message = "Can't reach the price feeds. Check your internet connection"
            else:
                self._message = f"All data sources failed: {reasons[0]}"
        else:
            self._failures = 0
            delay = self.config.interval
            if impaired:
                errors = {**slow, **self._candle_errors, **self._quote_errors}
                self._status = "degraded"
                self._message = (f"{', '.join(impaired)} unavailable ({errors[impaired[0]]}); "
                                 "other markets keep trading")
            else:
                self._status = "running"
                backups = {name: [s for s in self.symbols if self.feed.source(s) == name]
                           for name in ("coinbase", "binance")}
                notes = [f"{', '.join(symbols)} via {SOURCE_LABELS[name]}" for name, symbols in backups.items() if symbols]
                if self.mode == "demo":
                    self._message = "DEMO: synthetic prices, no network"
                elif notes:
                    self._message = f"All markets live ({'; '.join(notes)} backup)"
                else:
                    self._message = "All markets live"
        self._last_update = now
        self._next_update = now + delay
        self._poll_deadline = self._monotonic() + delay
        key = (self._status, tuple(impaired))
        if key != self._status_key:
            if self._status_key is not None or self._status != "running":
                level = {"running": "info", "degraded": "warning", "error": "error"}[self._status]
                self._log(now, level, "All markets live again" if self._status == "running" else self._message)
            self._status_key = key

    def _retry_delay(self) -> int:
        """Exponential backoff after consecutive total failures, capped at 5 minutes."""
        backoff = self.config.interval * 2 ** (self._failures - 1)
        return max(self.config.interval, min(backoff, MAX_BACKOFF_SECONDS))

    def note(self, level: str, message: str) -> None:
        """Add a line to the activity feed from another thread (trade alerts use it to report failures)."""
        with self._lock:
            self._log(self._clock(), level, message)

    def _log(self, now: float, level: str, message: str) -> None:
        event = (now, level, message)
        self._events.append(event)
        self._pending_events.append(event)

    def _save(self, now: float, snapshot=None) -> None:
        """Persist the fund in one transaction; unsaved trades and events are retried next time."""
        last_prices = {symbol: (price, self._marked_at.get(symbol, now))
                       for symbol, price in self.portfolio.prices.items()}
        try:
            self.store.save(inception=self.inception, symbols=self.symbols, portfolio=self.portfolio,
                            benchmark_entries=self.benchmark.entries, last_candles=self._last_candles,
                            new_trades=self._unsaved_trades, snapshot=snapshot, events=self._pending_events,
                            mode=self.mode, last_prices=last_prices, spreads=self._spreads.to_dict(self.symbols))
        except Exception as exc:
            error = describe_error(exc)
            if self._save_error is None:
                self._events.append((now, "error", f"Could not save the fund: {error}"))
            self._save_error = error
            self._pending_events = self._pending_events[-MEMORY_EVENTS:]
            return
        self._pending_events = []
        self._unsaved_trades = []
        if self._save_error is not None:
            self._save_error = None
            self._log(now, "info", "Saving works again")

    @property
    def save_error(self) -> str | None:
        """Why the last save failed, or None when the fund on disk is up to date."""
        return self._save_error

    # ----- state for the API -----

    def _build_state(self, now: float) -> dict:
        portfolio, prices = self.portfolio, self.portfolio.prices
        equity = portfolio.equity()
        start = portfolio.starting_capital
        return {
            "version": __version__,
            "mode": self.mode,
            "status": {
                "state": self._status, "message": self._message, "last_update": iso(self._last_update),
                "last_good_update": iso(self._last_good_update),
                "next_update": iso(self._next_update), "poll_seconds": self.config.interval,
                "consecutive_failures": self._failures,
            },
            "account": {
                "starting_capital": round(start, 2),
                "equity": round(equity, 2),
                "cash": round(portfolio.cash(), 2),
                "exposure_pct": round(portfolio.market_value() / equity * 100, 1) if equity > 0 else 0.0,
                "pnl": round(equity - start, 2),
                "return_pct": round(pct_change(equity, start), 2),
                "fees_paid": round(portfolio.fees_paid(), 2),
                "slippage_paid": round(portfolio.slippage_paid(), 2),
                "split": portfolio.split(),
                "spread": self._spreads.state(portfolio.slippage, self.symbols),
                "realized_pnl": round(portfolio.realized(), 2),
                "unrealized_pnl": round(portfolio.unrealized(), 2),
                "max_drawdown_pct": round(max_drawdown_pct([start] + [p[1] for p in self._series]), 2),
                "sharpe": self._sharpe(),
                "inception": iso(self.inception),
                "benchmark_return_pct": round(pct_change(self.benchmark.value(prices), start), 2),
                "day_change_pct": self._day_change(now, equity),
            },
            "strategies": [self._strategy_state(strategy, now) for strategy in self.strategies],
            "watch": self._watch_state(),
            "hunt": self._hunt_state(),
            "markets": [self._market_state(symbol, now) for symbol in self.symbols],
            "positions": [self._position_state(position) for position in portfolio.positions.values()],
            "trades": [trade.to_dict() for trade in reversed(portfolio.trades[-STATE_TRADES:])],
            "equity_curve": [
                {"t": iso(t), "equity": round(eq, 2), "benchmark": round(bench, 2)}
                for t, eq, bench in downsample(self._series, CURVE_POINTS)
            ],
            "backtest": self._backtest,
            "robustness": robustness_state(self._fast_replay if self._main_timeframe() != TIMEFRAME else self._backtest,
                                           self._long_rows, self._long_errors, self.strategies, self._long_at),
            "events": [
                {"time": iso(t), "level": level, "message": message}
                for t, level, message in list(self._events)[-STATE_EVENTS:][::-1]
            ],
        }

    # ----- long replays -----

    def refresh_long_replays(self) -> bool:
        """Re-run the 1h, 4h and 1d replays. Slow (several downloads), so it runs off the poll thread.

        Returns True when every timeframe worked. Never touches the paper fund.
        """
        with self._lock:
            symbols, strategies = list(self.symbols), list(self.strategies)
            capital, fee, slippage = self.portfolio.starting_capital, self.portfolio.fee, self.portfolio.slippage
        rows, errors = long_replays(self.feed.history, symbols, strategies, capital, fee, slippage)
        with self._lock:
            now = self._clock()
            first = self._long_at is None
            self._long_rows, self._long_errors, self._long_at = rows, errors, now
            if first and rows:
                longest = rows[-1]
                self._log(now, "info", f"Long replays finished, up to {longest['span']} of daily candles")
            for name, error in errors.items():
                self._log(now, "warning", f"{name} replay not available: {error}")
            self._state = self._build_state(now)
            state = self._state
        self._publish(state)
        return not errors

    def _run_long(self) -> None:
        while not self._stop_event.is_set():
            try:
                ok = self.refresh_long_replays()
            except Exception as exc:  # a failed long replay must never stop the fund
                ok = False
                with self._lock:
                    self._log(self._clock(), "warning", f"Long replays failed: {describe_error(exc)}")
            self._long_wake.wait(REFRESH_SECONDS if ok else RETRY_SECONDS)
            self._long_wake.clear()

    def _watch_state(self) -> list[dict]:
        """What each paper robot is waiting for on each market, closest first."""
        rows = []
        for strategy in self.strategies:
            for symbol in self.symbols:
                candles = self._candles_for(symbol, strategy.timeframe)
                position = self.portfolio.position(strategy.id, symbol)
                try:
                    watch = strategy.watch(candles, position, LOOKBACK)
                except Exception:  # a custom strategy's bug only costs its line
                    continue
                if not watch:
                    continue
                quote = self._quotes.get(symbol)
                now_price = quote.price if quote else (candles[-1].c if candles else None)
                level = watch.get("level")
                distance = None
                if level and now_price:
                    distance = round((level / now_price - 1) * 100, 2)
                decides = (candles[-1].t + 2 * strategy.timeframe) if candles else None
                rows.append({"strategy": strategy.id, "name": strategy.name, "symbol": symbol,
                             "side": watch["side"], "level": _round_indicator(level), "distance_pct": distance,
                             "price": _round_indicator(now_price), "decides_at": iso(decides),
                             "text": f"Paper robot {strategy.name}, {'Gold' if symbol == 'GOLD' else symbol}: "
                                     f"{watch['text']}."})
        return sorted(rows, key=lambda r: (r["distance_pct"] is None, abs(r["distance_pct"] or 0)))

    def _sharpe(self) -> float | None:
        value = sharpe_ratio([(t, eq) for t, eq, _ in self._series])
        return None if value is None else round(value, 2)

    def _day_change(self, now: float, equity: float) -> float | None:
        """Change over the last 24 hours: from the starting capital while the fund is younger than
        that, else from the snapshot taken 24h ago. None if the fund was off at that moment."""
        day_ago = now - DAY
        if self.inception > day_ago:
            return round(pct_change(equity, self.portfolio.starting_capital), 2)
        earlier = [point for point in self._series if point[0] <= day_ago]
        if not earlier or day_ago - earlier[-1][0] > DAY_CHANGE_TOLERANCE_SECONDS:
            return None
        return round(pct_change(equity, earlier[-1][1]), 2)

    def _strategy_state(self, strategy: Strategy, now: float) -> dict:
        summary = self.portfolio.strategy_summary(strategy.id)
        return {"id": strategy.id, "name": strategy.name, "description": strategy.description, **summary,
                "vs_replay": self._vs_replay(strategy.id, summary["return_pct"], now),
                "warmup": strategy.warmup, "timeframe": strategy.timeframe, "params": dict(strategy.params)}

    def _vs_replay(self, sid: str, live_return_pct: float, now: float) -> dict | None:
        """The live paper record next to what the replay expected over the same time. None without a replay."""
        replay = self._backtest or {}
        row = next((r for r in replay.get("strategies", []) if r["id"] == sid), None)
        if not row or not row.get("bar_drift") or not replay.get("bar_seconds"):
            return None
        bars = max(0.0, now - self.inception) / replay["bar_seconds"]
        return versus_replay(live_return_pct, bars, *row["bar_drift"], min_bars=DAY / replay["bar_seconds"])

    def _market_state(self, symbol: str, now: float) -> dict:
        quote = self._quotes.get(symbol)
        candles = self._candles.get(symbol, [])
        window = candles[-LOOKBACK:]
        indicators = {}
        for strategy in self.strategies:
            try:
                indicators.update(strategy.indicators(self._candles_for(symbol, strategy.timeframe)[-LOOKBACK:]))
            except Exception:  # a buggy custom strategy only loses its readout
                continue
        have, need = min(((len(self._candles_for(symbol, s.timeframe)), s.warmup) for s in self.strategies),
                         key=lambda pair: pair[0] - pair[1], default=(len(candles), 0))
        change = self._change_24h(quote, candles)
        return {
            "symbol": symbol,
            "display": self.feed.display(symbol),
            "source": self.feed.source(symbol),
            "price": quote.price if quote else None,
            "change_24h_pct": None if change is None else round(change, 2),
            "updated": iso(quote.t) if quote else None,
            "stale": (quote is None or symbol in self._quote_errors or symbol in self._restored
                      or now - quote.t > QUOTE_STALE_SECONDS),
            "warming_up": None if have >= need else {
                "have": have, "need": need, "pct": round(have / need * 100, 1)},
            "sparkline": [candle.c for candle in candles[-SPARKLINE_POINTS:]],
            "indicators": {name: _round_indicator(value) for name, value in indicators.items()},
            "reference": self._reference_state(symbol, quote),
            "error": self._quote_errors.get(symbol) or self._candle_errors.get(symbol)
            or next((error for (name, _), error in self._slow_errors.items() if name == symbol), None),
        }

    @staticmethod
    def _change_24h(quote: Quote | None, candles: list[Candle]) -> float | None:
        """Price change against the open of the candle 24 hours back, the same for every source.
        Falls back to the quote's own open only when the candles do not reach back that far."""
        if quote is None:
            return None
        since = quote.t - DAY
        index = bisect.bisect_right([candle.t for candle in candles], since) - 1
        if index >= 0 and since - candles[index].t < 2 * TIMEFRAME and candles[index].o > 0:
            return pct_change(quote.price, candles[index].o)
        return quote.change_pct

    def _reference_state(self, symbol: str, quote: Quote | None) -> dict | None:
        """``stale`` means the market is closed (quote older than 1h); ``error`` means the fetch failed."""
        reference = self._references.get(symbol)
        error = self._reference_errors.get(symbol)
        if reference is None and error is None:
            return None
        return {
            "source": "swissquote", "label": "XAU/USD spot",
            "price": round(reference.price, 2) if reference else None,
            "basis_pct": round(pct_change(quote.price, reference.price), 2) if reference and quote else None,
            "stale": bool(reference and reference.stale),
            "updated": iso(reference.t) if reference else None,
            "error": error,
        }

    def _position_state(self, position) -> dict:
        price = self.portfolio.price_of(position.symbol, position.avg_entry)
        pnl = (price - position.avg_entry) * position.qty
        return {
            "strategy": position.strategy, "symbol": position.symbol, "qty": round(position.qty, 8),
            "avg_price": round(position.avg_entry, 6), "price": price,
            "market_value": round(position.qty * price, 2), "unrealized_pnl": round(pnl, 2),
            "unrealized_pct": round(pct_change(price, position.avg_entry), 2),
            "opened": iso(position.opened_at),
        }

    # ----- threading and pub/sub -----

    def _hunt_state(self) -> dict | None:
        """What the strategy hunter (``--hunt``, its own process) last wrote, or None if it never ran here."""
        from .hunt import read_summary

        return read_summary(self.config.data_dir)

    def snapshot(self) -> dict:
        """A deep copy of the current state (safe to serialize or modify)."""
        with self._lock:
            return copy.deepcopy(self._state)

    def all_trades(self) -> list[dict]:
        """Every trade of the fund (not just the latest 100 in the state), newest first."""
        with self._lock:
            return [trade.to_dict() for trade in reversed(self.portfolio.trades)]

    def subscribe(self) -> queue.Queue:
        """A queue that receives every new state; the oldest is dropped if the reader falls behind."""
        updates: queue.Queue = queue.Queue(maxsize=SUBSCRIBER_QUEUE_SIZE)
        with self._lock:
            self._subscribers.append(updates)
        return updates

    def unsubscribe(self, updates: queue.Queue) -> None:
        with self._lock:
            if updates in self._subscribers:
                self._subscribers.remove(updates)

    def _publish(self, state: dict) -> None:
        with self._lock:
            subscribers = list(self._subscribers)
        for updates in subscribers:
            while True:
                try:
                    updates.put_nowait(state)
                    break
                except queue.Full:
                    try:
                        updates.get_nowait()
                    except queue.Empty:
                        pass

    def start(self) -> None:
        """Poll forever in a daemon thread (first poll immediately)."""
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="mini-hedge-fund-engine", daemon=True)
        self._thread.start()
        if getattr(self.feed, "history", None) and not (self._long_thread and self._long_thread.is_alive()):
            self._long_thread = threading.Thread(target=self._run_long, name="mini-hedge-fund-long-replays",
                                                 daemon=True)
            self._long_thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        self._long_wake.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout)

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.tick()
            except Exception as exc:  # keep polling; the next tick may well succeed
                with self._lock:
                    now = self._clock()
                    self._status, self._message = "error", f"Unexpected error: {describe_error(exc)}"
                    self._next_update = now + self.config.interval
                    self._poll_deadline = self._monotonic() + self.config.interval
                    self._log(now, "error", self._message)
                    self._state = self._build_state(now)
                    state = self._state
                self._publish(state)
            self._stop_event.wait(self.seconds_to_next_poll())

    def seconds_to_next_poll(self) -> float:
        """Measured on the monotonic clock, so setting the system clock back cannot stall polling."""
        return max(1.0, (self._poll_deadline or 0) - self._monotonic())


def make_demo_engine(tmpdir, now: float | None = None, tick: bool = True) -> Engine:
    """A demo-mode engine storing its fund under ``tmpdir``; with ``now`` its clock is frozen.

    Handy for tests (the server tests use it): no network, deterministic prices for a seed.
    """
    config = Config(demo=True, data_dir=Path(tmpdir), open_browser=False)
    clock = (lambda: now) if now is not None else time.time
    engine = Engine(config, DemoFeed(seed=config.seed, clock=clock), Store(config.db_path), clock=clock)
    if tick:
        engine.tick()
    return engine

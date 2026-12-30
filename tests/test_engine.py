"""Engine ticks with a fake feed: trading, failures, persistence, reset and pub/sub."""

import queue
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from support import FakeFeed, make_candles

from hedgefund import engine as engine_module
from hedgefund.backtest import run_backtest, trade_closed_candle
from hedgefund.config import Config
from hedgefund.engine import Engine, make_demo_engine
from hedgefund.market import DAY, TIMEFRAME, Reference
from hedgefund.store import Store, StoreError
from hedgefund.strategies import CLASSIC, STRATEGIES, TrendFollowing

STATE_KEYS = {"version", "mode", "status", "account", "strategies", "markets", "positions",
              "trades", "equity_curve", "backtest", "robustness", "watch", "hunt", "events"}
STATUS_KEYS = {"state", "message", "last_update", "last_good_update", "next_update", "poll_seconds",
               "consecutive_failures"}
ACCOUNT_KEYS = {"starting_capital", "equity", "cash", "exposure_pct", "pnl", "return_pct", "fees_paid",
                "max_drawdown_pct", "sharpe", "inception", "benchmark_return_pct", "day_change_pct"}
STRATEGY_KEYS = {"id", "name", "description", "allocation", "equity", "pnl", "return_pct", "trades",
                 "closed_trades", "win_rate", "exposure_pct", "params"}
MARKET_KEYS = {"symbol", "display", "source", "price", "change_24h_pct", "updated", "stale", "warming_up",
               "sparkline", "indicators", "reference"}
POSITION_KEYS = {"strategy", "symbol", "qty", "avg_price", "price", "market_value", "unrealized_pnl",
                 "unrealized_pct", "opened"}
TRADE_KEYS = {"id", "time", "strategy", "symbol", "side", "qty", "price", "fee", "notional", "realized_pnl",
              "reason"}

QUIET = [100.0] * 60  # no strategy trades on a flat line
DIP = [100.0] * 59 + [90.0]  # Mean Reversion buys this candle


class EngineTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(data_dir=Path(self.tmp.name), symbols=["BTC", "ETH"], interval=60,
                             open_browser=False)
        self.feed = FakeFeed({"BTC": make_candles(DIP), "ETH": make_candles(QUIET)})
        self.engine = self.new_engine()

    def tearDown(self):
        self.engine.stop()
        self.tmp.cleanup()

    def new_engine(self):
        return Engine(self.config, self.feed, Store(self.config.db_path), strategies=CLASSIC, clock=self.feed.now)


class StateTest(EngineTestCase):
    def test_state_before_first_tick(self):
        state = self.engine.snapshot()
        self.assertEqual(set(state), STATE_KEYS)
        self.assertEqual(state["status"]["state"], "starting")
        self.assertIsNone(state["backtest"])
        self.assertEqual(state["account"]["equity"], 10_000)

    def test_tick_produces_the_documented_state(self):
        state = self.engine.tick()
        self.assertEqual(set(state), STATE_KEYS)
        self.assertEqual((state["version"], state["mode"]), ("1.0.0", "live"))
        self.assertEqual(set(state["status"]), STATUS_KEYS)
        self.assertEqual(state["status"]["state"], "running")
        self.assertTrue(state["status"]["last_update"].endswith("Z"))
        self.assertTrue(ACCOUNT_KEYS <= set(state["account"]))
        for strategy in state["strategies"]:
            self.assertTrue(STRATEGY_KEYS <= set(strategy))
            # a fund that started a moment ago is too young to judge against its replay
            self.assertIn(strategy["vs_replay"]["verdict"] if strategy["vs_replay"] else None, {None, "too_early"})
            self.assertAlmostEqual(sum(strategy["split"].values()), strategy["pnl"], delta=0.05)
        for market in state["markets"]:
            self.assertTrue(MARKET_KEYS <= set(market))
            self.assertIsNone(market["warming_up"])
            self.assertEqual(len(market["sparkline"]), 60)
            self.assertEqual(set(market["indicators"]), {"ema_fast", "ema_slow", "zscore"})
        self.assertEqual(len(state["positions"]), 1)
        self.assertEqual(set(state["positions"][0]), POSITION_KEYS)
        self.assertEqual(len(state["trades"]), 1)
        self.assertEqual(set(state["trades"][0]), TRADE_KEYS)
        trade = state["trades"][0]
        self.assertEqual((trade["strategy"], trade["symbol"], trade["side"]), ("meanrev", "BTC", "buy"))
        self.assertIn("Mean Reversion bought", state["events"][0]["message"])
        self.assertEqual(len(state["equity_curve"]), 1)
        self.assertEqual(state["backtest"]["bars"], 60)

    def test_snapshot_is_a_copy(self):
        self.engine.tick()
        self.engine.snapshot()["account"]["equity"] = -1
        self.assertNotEqual(self.engine.snapshot()["account"]["equity"], -1)

    def test_accounting_closes_after_round_trip(self):
        self.engine.tick()
        self.feed.add_candle("BTC", 100.0)  # back to the mean: sell
        state = self.engine.tick()
        sell = state["trades"][0]
        self.assertEqual(sell["side"], "sell")
        self.assertIn("reverted to mean", sell["reason"])
        account = state["account"]
        self.assertAlmostEqual(account["equity"], 10_000 + account["realized_pnl"], places=1)
        self.assertEqual(state["positions"], [])

    def test_uses_the_shared_decision_path(self):
        with mock.patch.object(engine_module, "trade_closed_candle", wraps=trade_closed_candle) as decide:
            self.engine.tick()
        self.assertEqual(decide.call_count, 4)  # 2 symbols x 2 strategies, one new candle each

    def test_young_fund_measures_from_starting_capital(self):
        """Regression: 'Today' and max drawdown ignored the entry costs paid on the first poll."""
        account = self.engine.tick()["account"]
        self.assertLess(account["return_pct"], 0)  # the buy paid fees
        self.assertEqual(account["day_change_pct"], account["return_pct"])
        self.assertLess(account["max_drawdown_pct"], 0)

    def test_day_change_is_none_when_the_fund_was_off_24h_ago(self):
        """Regression: after 3 days off, a 3-day move was labelled as the 24h change."""
        now = self.feed.now()
        self.engine.inception = now - 4 * DAY
        self.engine._series = [(now - 3 * DAY, 10_000.0, 10_000.0), (now - 60, 10_100.0, 10_000.0)]
        self.assertIsNone(self.engine._day_change(now, 10_100.0))
        self.engine._series.insert(1, (now - DAY - 120, 10_050.0, 10_000.0))
        self.assertAlmostEqual(self.engine._day_change(now, 10_100.0), round((10_100 / 10_050 - 1) * 100, 2))

    def test_24h_change_comes_from_candles_not_the_utc_day_open(self):
        """Regression: Kraken's 'o' (00:00 UTC open) was shown as the 24-hour change."""
        closes = [100.0 + i for i in range(120)]
        self.feed.candles_by_symbol["ETH"] = make_candles(closes)
        self.feed.quote_open = {"ETH": 200.0}
        state = self.engine.tick()
        eth = next(m for m in state["markets"] if m["symbol"] == "ETH")
        candles = self.feed.candles_by_symbol["ETH"]
        day_ago = next(c for c in reversed(candles) if c.t <= self.feed.now() - DAY)
        self.assertAlmostEqual(eth["change_24h_pct"], round((closes[-1] / day_ago.o - 1) * 100, 2))
        self.feed.candles_by_symbol["ETH"] = make_candles(closes[-60:])  # under a day of candles: fall back
        self.engine._candles["ETH"] = self.feed.candles_by_symbol["ETH"]
        self.assertAlmostEqual(self.engine.tick()["markets"][1]["change_24h_pct"], round((closes[-1] / 200 - 1) * 100, 2))


class OneTradePerCandleTest(EngineTestCase):
    def test_repeated_ticks_on_the_same_candle_trade_once(self):
        for _ in range(3):
            self.engine.tick()
        self.assertEqual(len(self.engine.snapshot()["trades"]), 1)

    def test_restart_does_not_retrade_the_last_candle(self):
        self.engine.tick()
        resumed = self.new_engine()
        self.assertTrue(resumed.resumed)
        self.assertTrue(resumed.startup_message().startswith("Resumed fund from "))
        state = resumed.tick()
        self.assertEqual(len(state["trades"]), 1)
        self.assertEqual(len(state["positions"]), 1)
        self.assertEqual(len(Store(self.config.db_path).all_trades()), 1)

    def test_resume_values_the_fund_at_its_saved_prices(self):
        """Regression: a resumed fund was valued at cost until the first good quote."""
        self.feed.add_candle("BTC", 95.0)
        saved = self.engine.tick()["account"]["equity"]
        self.feed.failing = {"BTC", "ETH"}
        resumed = self.new_engine()
        state = resumed.snapshot()
        self.assertEqual(state["account"]["equity"], saved)
        self.assertTrue(all(m["stale"] and m["price"] for m in state["markets"]))
        self.assertEqual(resumed.tick()["account"]["equity"], saved)  # an outage changes nothing

    def test_resume_keeps_saved_symbols(self):
        self.engine.tick()
        self.config.symbols = ["SOL"]
        resumed = self.new_engine()
        self.assertEqual(resumed.symbols, ["BTC", "ETH"])
        self.assertIn("--symbols is ignored", " ".join(e["message"] for e in resumed.snapshot()["events"]))


class LateCandleTest(EngineTestCase):
    """Regression: only the newest closed candle was evaluated, so a crossover on a candle that
    arrived late (a failed fetch, a slow feed, an hourly --once job) was silently lost."""

    def setUp(self):
        super().setUp()
        self.config = Config(data_dir=Path(self.tmp.name) / "late", symbols=["BTC"], open_browser=False)
        self.trend = TrendFollowing(fast=5, slow=20, atr_stop=0)
        self.closes = [100.0 - 0.2 * i for i in range(60)] + [88.2 + 0.8 * i for i in range(40)]
        self.cross = next(i for i in range(25, len(self.closes))
                          if self.trend.signal(make_candles(self.closes[:i + 1]), False))

    def engine_until(self, last):
        self.feed.candles_by_symbol = {"BTC": make_candles(self.closes[:last + 1])}
        return Engine(self.config, self.feed, Store(self.config.db_path), strategies=[self.trend], clock=self.feed.now)

    def test_two_late_candles_are_both_evaluated(self):
        engine = self.engine_until(self.cross - 1)
        self.assertEqual(engine.tick()["trades"], [])
        for close in self.closes[self.cross:self.cross + 2]:  # the crossover and the next candle at once
            self.feed.add_candle("BTC", close)
        trades = engine.tick()["trades"]
        self.assertEqual([t["side"] for t in trades], ["buy"])
        replay = run_backtest(self.feed.candles_by_symbol, [self.trend], 10_000, bars=3)
        self.assertEqual(trades[0]["reason"], replay["trades"][0]["reason"])  # the same decision as the replay

    def test_more_than_an_hour_behind_is_skipped_with_a_warning(self):
        engine = self.engine_until(self.cross - 1)
        engine.tick()
        for close in self.closes[self.cross:self.cross + 6]:
            self.feed.add_candle("BTC", close)
        state = engine.tick()
        self.assertEqual(state["trades"], [])
        self.assertIn("Skipped 5 older BTC candles", state["events"][0]["message"])


class FailureTest(EngineTestCase):
    def test_one_symbol_failing_is_degraded(self):
        self.feed.failing = {"ETH"}
        state = self.engine.tick()
        self.assertEqual(state["status"]["state"], "degraded")
        self.assertIn("ETH", state["status"]["message"])
        eth = next(m for m in state["markets"] if m["symbol"] == "ETH")
        self.assertTrue(eth["stale"])
        self.assertIsNone(eth["price"])
        self.assertEqual(len(state["trades"]), 1)  # BTC still trades

    def test_all_failing_is_error_with_backoff(self):
        self.feed.failing = {"BTC", "ETH"}
        delays = []
        for _ in range(5):
            state = self.engine.tick()
            self.assertEqual(state["status"]["state"], "error")
            delays.append(self.engine._next_update - self.feed.now())
        self.assertEqual(delays, [60, 120, 240, 300, 300])
        self.assertEqual(state["status"]["consecutive_failures"], 5)
        self.assertNotIn("Retrying", state["status"]["message"])  # the countdown comes from next_update
        self.assertIsNone(state["status"]["last_good_update"])
        self.assertEqual(state["equity_curve"], [])  # an outage is never charted as data
        self.feed.failing = set()
        state = self.engine.tick()
        self.assertEqual(state["status"]["state"], "running")
        self.assertEqual(state["status"]["consecutive_failures"], 0)
        self.assertEqual(state["events"][0]["message"], "All markets live again")

    def test_unreachable_feeds_get_a_plain_message(self):
        quotes = ({}, {"BTC": "Kraken: can't connect; Coinbase: can't connect", "ETH": "Kraken: can't connect"})
        with mock.patch.object(self.feed, "quotes", return_value=quotes):
            state = self.engine.tick()
        self.assertEqual(state["status"]["message"], "Can't reach the price feeds. Check your internet connection")

    def test_stale_quotes_are_never_traded_or_marked(self):
        """Regression: a two-hour-old Coinbase page was traded on while the status said 'All markets live'."""
        self.feed.quote_age = 2 * 3600
        state = self.engine.tick()
        self.assertEqual(state["status"]["state"], "error")
        self.assertIn("price is 2h 0m old", state["status"]["message"])
        self.assertEqual(state["trades"], [])
        self.assertEqual(self.engine.portfolio.prices, {})

    def test_save_failures_are_reported_until_saving_works_again(self):
        """Regression: failed saves were invisible and the shutdown still said 'Fund saved'."""
        with mock.patch.object(self.engine.store, "save", side_effect=sqlite3.OperationalError("disk I/O error")):
            self.engine.tick()
            state = self.engine.tick()
        self.assertEqual(state["status"]["state"], "degraded")
        self.assertIn("Could not save the fund", state["status"]["message"])
        self.assertIsNotNone(self.engine.save_error)
        messages = [e["message"] for e in state["events"]]
        self.assertEqual(sum("Could not save" in m for m in messages), 1)  # logged once, not every poll
        state = self.engine.tick()
        self.assertEqual(state["status"]["state"], "running")
        self.assertIsNone(self.engine.save_error)
        self.assertEqual(state["events"][0]["message"], "Saving works again")
        self.assertEqual(len(Store(self.config.db_path).all_trades()), 1)  # the trade made while failing is kept

    def test_reference_outage_is_not_market_closed(self):
        """Regression: a Swissquote failure was shown as 'Market closed'."""
        now = self.feed.now()
        self.engine._references["ETH"] = Reference(price=100.0, t=now - 60, stale=False)
        self.feed.reference_errors = {"ETH": "Swissquote: timed out"}
        state = self.engine.tick()
        reference = next(m for m in state["markets"] if m["symbol"] == "ETH")["reference"]
        self.assertEqual((reference["stale"], reference["error"]), (False, "Swissquote: timed out"))

    def test_poll_schedule_ignores_wall_clock_changes(self):
        """Regression: setting the clock back an hour stalled polling for an hour."""
        self.engine.tick()
        now = self.feed.now()
        self.engine._clock = lambda: now - 3600
        self.assertLessEqual(self.engine.seconds_to_next_poll(), self.config.interval)

    def test_feed_exception_is_contained(self):
        with mock.patch.object(self.feed, "quotes", side_effect=RuntimeError("boom")):
            state = self.engine.tick()
        self.assertEqual(state["status"]["state"], "error")


class ResetAndPubSubTest(EngineTestCase):
    def test_reset_wipes_the_fund(self):
        self.engine.tick()
        updates = self.engine.subscribe()
        self.engine.reset()
        state = self.engine.snapshot()
        self.assertEqual(updates.get_nowait()["trades"], [])
        self.assertEqual(state["trades"], [])
        self.assertEqual(state["positions"], [])
        self.assertEqual(state["account"]["equity"], 10_000)
        self.assertIsNotNone(state["backtest"])  # market data survives a reset
        self.assertEqual(Store(self.config.db_path).all_trades(), [])
        self.assertIn("reset", state["events"][0]["message"])

    def test_subscribers_get_every_tick_and_drop_oldest(self):
        updates = self.engine.subscribe()
        for _ in range(7):
            self.engine.tick()
        received = []
        while True:
            try:
                received.append(updates.get_nowait())
            except queue.Empty:
                break
        self.assertEqual(len(received), 5)
        self.assertEqual(received[-1], self.engine.snapshot())
        self.engine.unsubscribe(updates)
        self.engine.tick()
        self.assertTrue(updates.empty())


class ModeTest(unittest.TestCase):
    """Regression: --demo and live shared ./data/fund.db, so each resumed and corrupted the other."""

    def test_demo_and_live_never_resume_each_other(self):
        with tempfile.TemporaryDirectory() as tmp:
            demo = make_demo_engine(tmp, now=1_797_000_030.0)
            self.assertEqual(Store(demo.config.db_path).load_candles("BTC", 10), [])  # no synthetic cache
            live_config = Config(data_dir=Path(tmp), open_browser=False)
            feed = FakeFeed({"BTC": make_candles(QUIET)})
            with self.assertRaisesRegex(StoreError, "holds a DEMO fund"):
                Engine(live_config, feed, Store(live_config.db_path), clock=feed.now)
        with tempfile.TemporaryDirectory() as tmp:
            config = Config(data_dir=Path(tmp), symbols=["BTC"], open_browser=False)
            feed = FakeFeed({"BTC": make_candles(QUIET)})
            Engine(config, feed, Store(config.db_path), clock=feed.now).tick()
            with self.assertRaisesRegex(StoreError, "holds a LIVE fund"):
                make_demo_engine(tmp, now=1_797_000_030.0, tick=False)


class DemoEngineTest(unittest.TestCase):
    def test_make_demo_engine(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = make_demo_engine(tmp, now=1_797_000_030.0)
            state = engine.snapshot()
            self.assertEqual(state["mode"], "demo")
            self.assertEqual(state["status"]["state"], "running")
            self.assertEqual({m["source"] for m in state["markets"]}, {"demo"})
            self.assertEqual([s["id"] for s in state["strategies"]], [s.id for s in STRATEGIES])
            self.assertEqual((state["backtest"]["timeframe"], state["backtest"]["bars"]), ("1d", 552))
            again = make_demo_engine(Path(tmp) / "second", now=1_797_000_030.0)
            self.assertEqual(again.snapshot()["backtest"], state["backtest"])  # deterministic

    def test_lab_covers_the_same_days_as_the_replay(self):
        """Regression: the lab began 15 days before the replay, so holding had two different results on one page."""
        with tempfile.TemporaryDirectory() as tmp:
            engine = make_demo_engine(tmp, now=1_797_000_030.0)
            replay = engine.snapshot()["backtest"]
            usual = {row["id"]: row["return_pct"] for row in replay["strategies"]}
            for robot, settings in [("trend1d", {}), ("trend1d", {"fast": "10", "slow": "30"}),
                                    ("trend1d", {"slow": "200"}), ("breakout1d", {"high_days": "100"})]:
                whole, first, second = engine.lab(robot, settings)["periods"]
                self.assertEqual((whole["from"], whole["to"], whole["bars"]), (replay["from"], replay["to"], replay["bars"]))
                self.assertEqual(whole["hold_return_pct"], replay["benchmark_return_pct"])
                self.assertEqual(whole["usual"]["return_pct"], usual[robot])
                self.assertEqual((first["from"], first["to"], second["to"]), (whole["from"], second["from"], whole["to"]))

    def test_thread_start_and_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = make_demo_engine(tmp, tick=False)
            updates = engine.subscribe()
            engine.start()
            try:
                state = updates.get(timeout=30)
                self.assertEqual(state["status"]["state"], "running")
            finally:
                engine.stop()
            self.assertFalse(engine._thread.is_alive())


if __name__ == "__main__":
    unittest.main()


class LongReplayEngineTest(unittest.TestCase):
    def test_long_replays_fill_the_state_and_never_touch_the_fund(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = make_demo_engine(tmp, now=1_797_000_030.0)
            before = engine.snapshot()
            self.assertTrue(before["robustness"]["pending"])
            self.assertEqual([p["timeframe"] for p in before["robustness"]["periods"]], ["15m"])
            updates = engine.subscribe()
            self.assertTrue(engine.refresh_long_replays())
            after = updates.get(timeout=1)
            self.assertEqual([p["timeframe"] for p in after["robustness"]["periods"]], ["15m", "1h", "4h", "1d"])
            self.assertFalse(after["robustness"]["pending"])
            self.assertTrue(after["robustness"]["verdict"])
            self.assertEqual(after["account"], before["account"])
            self.assertEqual(after["trades"], before["trades"])
            engine.reset()
            self.assertTrue(engine.snapshot()["robustness"]["pending"])  # recomputed for the new fund
            engine.store.close() if hasattr(engine.store, "close") else None

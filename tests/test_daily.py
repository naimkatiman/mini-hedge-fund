"""The daily robots: sizing, joining a running move, catching up after a gap, late daily candles."""

import sys
import tempfile
import threading
import unittest
from pathlib import Path

from support import FakeFeed, make_candles

from hedgefund.backtest import catch_up, run_backtest, standing_position
from hedgefund.config import Config
from hedgefund.engine import SLOW_CANDLE_RETRY_SECONDS, Engine
from hedgefund.market import DAY, TIMEFRAME, Candle, DemoFeed, FeedError
from hedgefund.portfolio import Portfolio, Position
from hedgefund.store import Store
from hedgefund.strategies import CLASSIC, STRATEGIES, DailyBreakout, DailyTrend, TrendFollowing, volatility

MIDNIGHT = 1_797_000_000 - 1_797_000_000 % DAY
CALM = [100.0 + (0.5 if i % 2 else 0.0) for i in range(100)]
WILD = [100.0 * (1.1 if i % 2 else 1.0) for i in range(100)]


def daily(closes, end=MIDNIGHT):
    """Daily candles whose last one closed at ``end``."""
    first = end - len(closes) * DAY
    return [Candle(first + i * DAY, c.o, c.h, c.l, c.c, c.v) for i, c in enumerate(make_candles(closes))]


class DailyFeed(FakeFeed):
    """A fake feed that also serves daily candles, at a clock the test moves."""

    def __init__(self, closes):
        super().__init__({"BTC": make_candles([closes[-1]] * 60, MIDNIGHT - 60 * TIMEFRAME)})
        self.closes, self.clock, self.published = list(closes), MIDNIGHT + 30, MIDNIGHT
        self.history_calls, self.history_fails = 0, False

    def now(self):
        return self.clock

    def next_days(self, *closes, publish=True):
        self.closes += closes
        self.clock += len(closes) * DAY
        self.candles_by_symbol["BTC"] = make_candles([closes[-1]] * 60, int(self.clock) // TIMEFRAME * TIMEFRAME - 60 * TIMEFRAME)
        if publish:
            self.published += len(closes) * DAY

    def history(self, symbol, seconds):
        self.history_calls += 1
        if self.history_fails:
            raise FeedError("Kraken: timed out")
        late = int(self.clock // DAY * DAY - self.published) // DAY
        return daily(self.closes[:len(self.closes) - late], self.published)


class DailyEngineCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = Config(data_dir=Path(self.tmp.name), symbols=["BTC"], open_browser=False)

    def engine(self, feed, strategies=None):
        return Engine(self.config, feed, Store(self.config.db_path), strategies=strategies, clock=feed.now)


class SizingTest(unittest.TestCase):
    def test_volatility_is_yearly_whatever_the_candle_size(self):
        day = volatility(daily(WILD), 30)
        self.assertAlmostEqual(day / volatility(make_candles(WILD), 30), (TIMEFRAME / DAY) ** 0.5, places=6)
        self.assertIsNone(volatility(daily(WILD)[:20], 30))

    def test_wild_markets_get_less_money(self):
        self.assertEqual(DailyBreakout().size(daily(CALM)), 1.0)
        wild = DailyBreakout().size(daily(WILD))
        self.assertAlmostEqual(wild, 0.4 / volatility(daily(WILD), 30))
        self.assertLess(wild, 0.3)
        self.assertEqual(DailyBreakout().size(daily(CALM[:10])), 0.0)  # unknown risk: no money
        self.assertEqual(TrendFollowing().size(daily(WILD)), 1.0)  # the classic robots are unchanged

    def test_buy_spends_only_its_share(self):
        portfolio = Portfolio(1_000, ["x"], ["BTC"])
        self.assertAlmostEqual(portfolio.buy("x", "BTC", 100.0, 1, "in", 0.25).notional, 250, delta=1)
        self.assertGreater(portfolio.sleeves["x"].cash, 749)
        self.assertIsNone(Portfolio(1_000, ["x"], ["BTC"]).buy("x", "BTC", 100.0, 1, "in", 0.0))


class RulesTest(unittest.TestCase):
    def test_breakout_compares_today_with_the_days_before(self):
        rule = DailyBreakout()
        self.assertIsNone(rule.signal(daily(CALM), False))
        self.assertEqual(rule.signal(daily(CALM + [101.0]), False).action, "buy")
        self.assertIsNone(rule.signal(daily(CALM + [101.0]), True))
        self.assertEqual(rule.signal(daily(CALM + [99.0]), True).action, "sell")
        self.assertIsNone(rule.signal(daily(CALM[:50] + [200.0]), False))  # not enough days yet

    def test_a_missed_cross_still_sells(self):
        """Regression: the trend exit needed a fresh cross, so one missed while off held through the whole fall."""
        falling = daily([100.0 + i for i in range(80)] + [180.0 - 2 * i for i in range(60)])
        for rule in (TrendFollowing(atr_stop=0), DailyTrend(atr_stop=0)):
            self.assertEqual(rule.signal(falling, True).action, "sell")
            self.assertIn("is below", rule.signal(falling, True).reason)
            self.assertIsNone(rule.signal(falling, False))


class CatchUpTest(unittest.TestCase):
    RUN = CALM + [101.0 + i for i in range(30)]

    def test_joins_a_running_move_and_then_agrees_with_the_rule(self):
        rule, candles = DailyBreakout(), daily(self.RUN)
        standing = standing_position(rule, candles)
        self.assertEqual(standing.opened_at, candles[100].t)
        portfolio = Portfolio(1_000, [rule.id], ["BTC"])
        trades = catch_up(portfolio, rule, "BTC", candles, 130.0, 5)
        self.assertIn("joined a move that started on", trades[0].reason)
        self.assertEqual(catch_up(portfolio, rule, "BTC", candles, 130.0, 6), [])  # already in line

    def test_the_trailing_stop_remembers_the_high_reached_while_off(self):
        """Regression: only the newest close was looked at, so the stop sat too low and sold days late."""
        rule, before = DailyTrend(), self.RUN
        portfolio = Portfolio(1_000, [rule.id], ["BTC"])
        catch_up(portfolio, rule, "BTC", daily(before), before[-1], 5)
        candles = daily(before + [150.0, 143.0, 142.0], MIDNIGHT + 3 * DAY)
        self.assertEqual(catch_up(portfolio, rule, "BTC", candles, 142.0, 6), [])
        self.assertEqual(portfolio.position(rule.id, "BTC").high_since_entry, 150.0)

    def test_leaves_a_move_that_ended(self):
        rule, candles = DailyBreakout(), daily(self.RUN + [90.0, 91.0, 92.0])
        portfolio = Portfolio(1_000, [rule.id], ["BTC"])
        portfolio.buy(rule.id, "BTC", 101.0, 1, "in")
        self.assertEqual([t.side for t in catch_up(portfolio, rule, "BTC", candles, 92.0, 5)], ["sell"])

    def test_no_position_without_a_move(self):
        rule = DailyBreakout()
        self.assertEqual(catch_up(Portfolio(1_000, [rule.id], ["BTC"]), rule, "BTC", daily(CALM), 100.0, 5), [])


class DailyEngineTest(DailyEngineCase):
    RUN = CatchUpTest.RUN

    def test_a_new_fund_joins_the_move_then_trades_once_a_day(self):
        feed = DailyFeed(self.RUN)
        engine = self.engine(feed)
        state = engine.tick()
        self.assertEqual({t["strategy"] for t in state["trades"]}, {"trend1d", "breakout1d"})
        self.assertEqual((state["status"]["state"], state["backtest"]["timeframe"]), ("running", "1d"))
        for _ in range(3):
            feed.clock += 900
            state = engine.tick()
        self.assertEqual((len(state["trades"]), feed.history_calls), (2, 1))  # one download a day
        feed.next_days(95.0)
        sold = [t for t in engine.tick()["trades"] if t["side"] == "sell"]
        self.assertEqual({t["strategy"] for t in sold}, {"trend1d", "breakout1d"})
        self.assertTrue(any("day low" in t["reason"] for t in sold))

    def test_a_late_daily_candle_is_asked_for_again(self):
        feed = DailyFeed(self.RUN)
        engine = self.engine(feed, [DailyBreakout()])
        engine.tick()
        feed.next_days(95.0, publish=False)
        self.assertEqual(len(engine.tick()["trades"]), 1)  # midnight passed but the candle is not out yet
        engine.tick()
        self.assertEqual(feed.history_calls, 2)  # no hammering
        feed.published += DAY
        feed.clock += SLOW_CANDLE_RETRY_SECONDS + 1
        self.assertEqual(engine.tick()["trades"][0]["side"], "sell")

    def test_no_daily_candles_means_no_trades_and_a_visible_warning(self):
        feed = DailyFeed(self.RUN)
        feed.history_fails = True
        engine = self.engine(feed)
        for _ in range(2):  # the second poll is inside the retry pause: the warning must stay
            state = engine.tick()
            self.assertEqual((state["trades"], state["status"]["state"]), ([], "degraded"))
            self.assertIn("timed out", state["markets"][0]["error"])
        feed.history_fails = False
        feed.clock += SLOW_CANDLE_RETRY_SECONDS + 1
        self.assertEqual((len(engine.tick()["trades"]), engine.snapshot()["status"]["state"]), (2, "running"))

    def test_an_exit_missed_while_off_is_made_on_return(self):
        feed = DailyFeed(self.RUN)
        self.engine(feed).tick()
        feed.next_days(90.0, 91.0, 92.0)
        state = self.engine(feed).tick()
        self.assertEqual(state["positions"], [])
        self.assertEqual([t["side"] for t in state["trades"]], ["sell", "sell", "buy", "buy"])

    def test_out_of_date_daily_candles_are_never_traded(self):
        feed = DailyFeed(self.RUN)
        feed.published -= 4 * DAY  # the source answers, but its page is four days old
        feed.history = lambda symbol, seconds: daily(self.RUN[:-4], feed.published)
        state = self.engine(feed).tick()
        self.assertEqual((state["trades"], state["status"]["state"]), ([], "degraded"))
        self.assertIn("out of date", state["markets"][0]["error"])

    def test_a_saved_fund_keeps_its_original_robots(self):
        feed = DailyFeed(self.RUN)
        self.engine(feed, CLASSIC).tick()
        resumed = self.engine(feed)
        self.assertEqual([s.id for s in resumed.strategies], ["trend", "meanrev"])
        self.assertIn("--reset", " ".join(e["message"] for e in resumed.snapshot()["events"]))
        self.assertIn("--reset", resumed.startup_message())  # said in the terminal too
        resumed.reset()
        self.assertEqual([s.id for s in resumed.strategies], [s.id for s in STRATEGIES])
        self.assertNotIn("--reset", resumed.startup_message())

    def test_reset_drops_the_old_robots_replay_at_once(self):
        """Regression: for up to 15 minutes the old robots' result was shown as the new robots' own."""
        feed = DailyFeed(self.RUN)
        engine = self.engine(feed, CLASSIC)
        engine.tick()
        engine._new_fund_strategies = list(STRATEGIES)
        engine.reset()
        self.assertIsNone(engine.snapshot()["backtest"])
        feed.clock += 30
        replay = engine.tick()["backtest"]
        self.assertEqual((replay["timeframe"], [s["id"] for s in replay["strategies"]]), ("1d", [s.id for s in STRATEGIES]))

    def test_the_15_minute_row_catches_up_after_a_failed_download(self):
        """Regression: it was only redone when a new daily candle arrived, so one bad poll lasted all day."""
        feed = DailyFeed(self.RUN)
        good, feed.candles_by_symbol["BTC"] = feed.candles_by_symbol["BTC"], []
        engine = self.engine(feed)
        engine.tick()
        self.assertIsNone(engine._fast_replay)
        feed.candles_by_symbol["BTC"] = good
        feed.clock += 900
        engine.tick()
        self.assertIsNotNone(engine._fast_replay)

    def test_demo_daily_prices_survive_two_threads(self):
        """Regression: the fund and the long replays grow the same demo path, which could corrupt it."""
        self.addCleanup(sys.setswitchinterval, sys.getswitchinterval())
        sys.setswitchinterval(1e-6)
        want = [c.c for c in DemoFeed(clock=lambda: MIDNIGHT).history("ETH", DAY)]
        for _ in range(20):
            feed, got = DemoFeed(clock=lambda: MIDNIGHT), []
            start = threading.Barrier(4)
            def read():
                start.wait()
                got.append([c.c for c in feed.history("ETH", DAY)])
            threads = [threading.Thread(target=read) for _ in range(4)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            self.assertEqual(got, [want] * 4)


class ReplayTest(unittest.TestCase):
    def test_replay_uses_no_future_prices(self):
        closes = [100 + 20 * ((i // 40) % 2) + (i * 7919 % 13) for i in range(500)]
        full = run_backtest({"BTC": daily(closes)}, STRATEGIES, 1_000, bars=10**9, timeframe=DAY, label="1d")
        cut = run_backtest({"BTC": daily(closes)[:450]}, STRATEGIES, 1_000, bars=10**9, timeframe=DAY, label="1d")
        self.assertGreater(len(cut["trades"]), 4)
        self.assertEqual([t for t in full["trades"] if t["time"] <= cut["to"]], cut["trades"])
        self.assertLessEqual(full["benchmark_max_drawdown_pct"], 0)


if __name__ == "__main__":
    unittest.main()

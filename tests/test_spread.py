"""The measured bid-ask spread against the slippage the fund charges."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from support import FakeFeed, load_fixture, make_candles

from hedgefund.cli import spread_line
from hedgefund.config import Config
from hedgefund.engine import Engine
from hedgefund.market import SYMBOLS, parse_kraken_ticker
from hedgefund.spread import KEEP, MIN_CHECKS, SpreadLog, half_spread_pct
from hedgefund.store import Store
from hedgefund.strategies import CLASSIC

QUIET = [100.0] * 60


class HalfSpreadTests(unittest.TestCase):
    def test_half_the_gap_as_a_percent_of_the_mid(self):
        self.assertAlmostEqual(half_spread_pct(99.9, 100.1), 0.1)

    def test_missing_or_crossed_quotes_give_nothing(self):
        for bid, ask in ((None, 100.0), (100.0, None), (0.0, 1.0), (101.0, 100.0)):
            self.assertIsNone(half_spread_pct(bid, ask))

    def test_kraken_ticker_gives_bid_and_ask(self):
        quotes = parse_kraken_ticker(load_fixture("kraken_ticker.json"), SYMBOLS.values(), 0)
        btc = quotes["BTC"]
        self.assertEqual((btc.bid, btc.ask), (47151.7, 47151.8))
        self.assertLess(half_spread_pct(btc.bid, btc.ask), 0.001)

    def test_a_crossed_or_zero_bid_is_dropped_but_the_price_kept(self):
        payload = load_fixture("kraken_ticker.json")
        payload["result"]["XXBTZUSD"]["b"][0] = "47200.0"  # above the ask
        payload["result"]["XETHZUSD"]["b"][0] = "0"
        quotes = parse_kraken_ticker(payload, SYMBOLS.values(), 0)
        for symbol in ("BTC", "ETH"):
            self.assertGreater(quotes[symbol].price, 0)
            self.assertEqual((quotes[symbol].bid, quotes[symbol].ask), (None, None))

    def test_a_ticker_without_bid_and_ask_still_gives_a_price(self):
        payload = load_fixture("kraken_ticker.json")
        for entry in payload["result"].values():
            entry.pop("b"), entry.pop("a")
        quotes = parse_kraken_ticker(payload, SYMBOLS.values(), 0)
        self.assertTrue(quotes)
        self.assertTrue(all(q.bid is None and q.ask is None for q in quotes.values()))


class SpreadLogTests(unittest.TestCase):
    def test_too_early_until_enough_checks(self):
        log = SpreadLog()
        for _ in range(MIN_CHECKS - 1):
            log.add("BTC", 99.99, 100.01)
        self.assertEqual(log.state(0.0005, ["BTC"])["verdict"], "too_early")
        log.add("BTC", 99.99, 100.01)
        state = log.state(0.0005, ["BTC"])
        self.assertEqual(state["verdict"], "covered")
        self.assertEqual(state["charged_pct"], 0.05)
        self.assertEqual(state["markets"][0]["checks"], MIN_CHECKS)

    def test_a_gap_wider_than_the_charge_is_flagged_on_the_widest_market(self):
        log = SpreadLog()
        for _ in range(MIN_CHECKS):
            log.add("BTC", 99.99, 100.01)  # 0.01% half-spread
            log.add("SOL", 99.8, 100.2)  # 0.2% half-spread, above the 0.05% charge
        state = log.state(0.0005, ["BTC", "SOL"])
        self.assertEqual((state["verdict"], state["worst"]), ("higher", "SOL"))
        self.assertIn("too kind", spread_line(state))

    def test_no_bid_and_ask_means_no_state(self):
        log = SpreadLog()
        self.assertFalse(log.add("BTC", None, None))
        self.assertIsNone(log.state(0.0005, ["BTC"]))
        self.assertIsNone(spread_line(None))

    def test_keeps_only_the_newest_checks_and_survives_a_round_trip(self):
        log = SpreadLog()
        for i in range(KEEP + 10):
            log.add("BTC", 100.0, 100.0 + i / 1000)
        saved = log.to_dict()
        self.assertEqual(len(saved["BTC"]), KEEP)
        self.assertEqual(SpreadLog(saved).to_dict(), saved)
        self.assertEqual(SpreadLog({"BTC": ["x", -1, 0.01]}).to_dict(), {"BTC": [0.01]})

    def test_a_market_with_too_few_checks_keeps_the_verdict_early(self):
        log = SpreadLog()
        for _ in range(MIN_CHECKS):
            log.add("BTC", 99.99, 100.01)
        log.add("SOL", 99.8, 100.2)  # wide, but only one check: it must not be hidden by "covered"
        state = log.state(0.0005, ["BTC", "SOL"])
        self.assertEqual((state["verdict"], state["worst"]), ("too_early", None))
        self.assertIn("1 price check", spread_line(state))

    def test_corrupt_saved_data_is_ignored(self):
        for saved in (None, [], "x", {"BTC": "x"}, {"BTC": [float("inf"), float("nan"), True, 0.02]}):
            self.assertEqual(SpreadLog(saved).to_dict().get("BTC", [0.02]), [0.02])

    def test_only_the_fund_markets_are_saved(self):
        log = SpreadLog({"BTC": [0.01], "DOGE": [0.3]})
        self.assertEqual(log.to_dict(["BTC"]), {"BTC": [0.01]})

    def test_the_median_ignores_one_wide_check(self):
        log = SpreadLog()
        for gap in (0.02, 0.02, 0.02, 0.02, 2.0):
            log.add("BTC", 100 - gap / 2, 100 + gap / 2)
        market = log.state(0.0005, ["BTC"])["markets"][0]
        self.assertAlmostEqual(market["median_pct"], 0.01, places=4)
        self.assertGreater(market["high_pct"], market["median_pct"])


class EngineSpreadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(data_dir=Path(self.tmp.name), symbols=["BTC", "ETH"], interval=60, open_browser=False)
        self.feed = FakeFeed({"BTC": make_candles(QUIET), "ETH": make_candles(QUIET)})

    def tearDown(self):
        self.tmp.cleanup()

    def engine(self):
        return Engine(self.config, self.feed, Store(self.config.db_path), strategies=CLASSIC, clock=self.feed.now)

    def test_each_check_is_measured_and_kept_across_a_restart(self):
        self.feed.spread = {"BTC": 0.02, "ETH": 0.04}
        first = self.engine()
        for _ in range(2):
            first.tick()
        first.stop()
        second = self.engine()
        state = second.tick()["account"]["spread"]
        second.stop()
        checks = {m["symbol"]: m["checks"] for m in state["markets"]}
        self.assertEqual(checks, {"BTC": 3, "ETH": 3})
        self.assertEqual((state["verdict"], state["worst"]), ("covered", "ETH"))
        self.assertIn("covers the quoted spread", spread_line(state))

    def test_a_feed_without_bid_and_ask_shows_nothing(self):
        engine = self.engine()
        self.assertIsNone(engine.tick()["account"]["spread"])
        engine.stop()

    def test_a_stale_quote_is_not_measured(self):
        self.feed.spread = {"BTC": 0.02}
        self.feed.quote_age = 10 ** 6
        engine = self.engine()
        self.assertIsNone(engine.tick()["account"]["spread"])
        engine.stop()

    def test_a_fund_saved_before_spreads_were_kept_still_loads(self):
        engine = self.engine()
        engine.tick()
        engine.stop()
        conn = sqlite3.connect(self.config.db_path)
        try:
            with conn:
                conn.execute("DELETE FROM meta WHERE key = 'spreads'")
        finally:
            conn.close()  # Windows can't delete the temp folder while a connection is open
        self.feed.spread = {"BTC": 0.02}
        again = self.engine()
        state = again.tick()["account"]["spread"]
        again.stop()
        self.assertEqual(state["markets"][0]["checks"], 1)

    def test_a_reset_keeps_the_measured_spread(self):
        self.feed.spread = {"BTC": 0.02}
        engine = self.engine()
        engine.tick()
        engine.reset()
        self.assertEqual(engine.snapshot()["account"]["spread"]["markets"][0]["checks"], 1)
        engine.stop()


if __name__ == "__main__":
    unittest.main()

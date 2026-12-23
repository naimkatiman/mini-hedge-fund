"""Long replays: the same strategies on 1h, 4h and daily candles, summarised honestly."""

import unittest

from support import make_candles

from hedgefund.market import Candle

from hedgefund.market import (COINBASE_HISTORY_URL, HISTORY_TIMEFRAMES, KRAKEN_HISTORY_URL, DemoFeed, FeedError,
                              MarketFeed)
from hedgefund.robustness import (compute, format_table, long_replays, robustness_state, span_words,
                                  summarize)
from hedgefund.strategies import CLASSIC as STRATEGIES

DAY = 86_400
NOW = 1_797_000_000


def spaced(closes, seconds, start_t):
    """make_candles, but ``seconds`` apart (make_candles spaces them 15 minutes apart)."""
    return [Candle(start_t + i * seconds, c.o, c.h, c.l, c.c, c.v) for i, c in enumerate(make_candles(closes))]


def rows_for(seconds, closes):
    """A Kraken OHLC payload for one pair, newest row still forming (Kraken always adds it)."""
    start = (NOW // seconds - len(closes)) * seconds
    rows = [[start + i * seconds, str(c), str(c * 1.01), str(c * 0.99), str(c), "0", "1.0", 1]
            for i, c in enumerate(closes)]
    return {"error": [], "result": {"XXBTZUSD": rows, "last": rows[-1][0]}}


class SpanWordsTest(unittest.TestCase):
    def test_plain_spans(self):
        self.assertEqual(span_words(7 * DAY), "7 days")
        self.assertEqual(span_words(23.6 * DAY), "3 weeks")
        self.assertEqual(span_words(94 * DAY), "3 months")
        self.assertEqual(span_words(567 * DAY), "1.5 years")
        self.assertEqual(span_words(3 * 3600), "1 day")


class HistoryFeedTest(unittest.TestCase):
    def test_kraken_interval_and_closed_candles_only(self):
        urls = []

        def fetch(url):
            urls.append(url)
            return rows_for(3600, [100 + i for i in range(10)])

        feed = MarketFeed(fetch_json=fetch, clock=lambda: NOW)
        candles = feed.history("BTC", 3600)
        self.assertEqual(urls, [KRAKEN_HISTORY_URL.format(pair="XBTUSD", minutes=60)])
        self.assertTrue(all(c.t + 3600 <= NOW for c in candles))
        self.assertEqual([c.c for c in candles][-1], 108.0)  # the forming row (109) is dropped

    def test_coinbase_fallback_for_daily_but_not_4h(self):
        def fetch(url):
            if "kraken" in url:
                raise FeedError("down")
            if "binance" in url:
                raise FeedError("can't connect")
            start = (NOW // DAY - 5) * DAY
            return [[start + i * DAY, 1, 2, 1, 1.5, 3] for i in range(5)][::-1]

        feed = MarketFeed(fetch_json=fetch, clock=lambda: NOW)
        self.assertEqual(len(feed.history("BTC", DAY)), 5)
        with self.assertRaisesRegex(FeedError, "^Kraken: down; Binance: "):
            feed.history("BTC", 14_400)  # Coinbase has no 4-hour candles, so Binance is next
        with self.assertRaisesRegex(FeedError, "^Kraken: down; Binance: "):
            feed.history("GOLD", DAY)  # PAXG is not on Coinbase
        self.assertIn("granularity={seconds}", COINBASE_HISTORY_URL)

    def test_binance_is_the_last_resort_for_long_candles(self):
        def fetch(url):
            if "binance" not in url:
                raise FeedError("down")
            self.assertIn("interval=4h", url)
            start = (NOW // 14_400 - 5) * 14_400  # the sixth one is still forming
            return [[(start + i * 14_400) * 1000, "1", "2", "0.5", "1.5", "3", 0] for i in range(6)]

        candles = MarketFeed(fetch_json=fetch, clock=lambda: NOW).history("GOLD", 14_400)
        self.assertEqual(len(candles), 5)  # the forming one is dropped
        self.assertTrue(all(c.t + 14_400 <= NOW for c in candles))

    def test_demo_history_is_deterministic_and_closed(self):
        a = DemoFeed(seed=1, clock=lambda: NOW).history("ETH", 14_400)
        b = DemoFeed(seed=1, clock=lambda: NOW).history("ETH", 14_400)
        self.assertEqual(a, b)
        self.assertEqual(len(a), 720)
        self.assertTrue(all(c.l <= min(c.o, c.c) and c.h >= max(c.o, c.c) for c in a))
        self.assertLessEqual(a[-1].t + 14_400, NOW)


class LongReplayTest(unittest.TestCase):
    def test_each_timeframe_is_replayed_and_failures_are_reported(self):
        def fetch_history(symbol, seconds):
            if seconds == 14_400:
                raise FeedError("Kraken: can't connect")
            closes = [100 * (1.002 ** i) for i in range(720)]  # a steady climb
            return spaced(closes, seconds, NOW - 721 * seconds)

        rows, errors = long_replays(fetch_history, ["BTC"], STRATEGIES, 10_000, 0.0026, 0.0005)
        self.assertEqual([row["timeframe"] for row in rows], ["1h", "1d"])
        self.assertEqual(errors, {"4h": "BTC: Kraken: can't connect"})
        daily = rows[-1]
        self.assertEqual(daily["span"], "1.5 years")
        self.assertGreater(daily["benchmark_return_pct"], 100)
        self.assertEqual({s["id"] for s in daily["strategies"]}, {s.id for s in STRATEGIES})
        self.assertLessEqual(len(daily["curve"]), 60)

    def test_a_market_without_candles_is_named(self):
        def fetch_history(symbol, seconds):
            if symbol == "GOLD":
                raise FeedError("Kraken: down")
            return spaced([100 + (i % 7) for i in range(400)], seconds, NOW - 401 * seconds)

        rows, errors = long_replays(fetch_history, ["BTC", "GOLD"], STRATEGIES, 10_000, 0.0026, 0.0005,
                                    timeframes=["1d"])
        self.assertEqual(errors, {})
        self.assertEqual(rows[0]["missing"], {"GOLD": "Kraken: down"})


class SummaryTest(unittest.TestCase):
    def period(self, hold, trend, meanrev, span="3 months"):
        return {"span": span, "benchmark_return_pct": hold, "strategies": [
            {"id": "trend", "return_pct": trend, "beat_hold": trend > hold},
            {"id": "meanrev", "return_pct": meanrev, "beat_hold": meanrev > hold},
        ]}

    def test_every_period(self):
        out = summarize([self.period(1, 2, 0), self.period(5, 9, 1, "1.5 years")], STRATEGIES)
        self.assertEqual(out["verdict"], "Trend Following beat buy-and-hold in every period tested, up to 1.5 years.")

    def test_never(self):
        out = summarize([self.period(5, 1, 2), self.period(5, 1, 2)], STRATEGIES)
        self.assertTrue(out["verdict"].startswith("Neither strategy beat buy-and-hold in any period"))

    def test_mixed_names_the_best_and_warns(self):
        out = summarize([self.period(5, 6, 1), self.period(5, 1, 2), self.period(5, 1, 6)], STRATEGIES)
        self.assertIn("No strategy beat buy-and-hold in most periods", out["verdict"])
        self.assertEqual([row["beat"] for row in out["strategies"]], [1, 1])

    def test_state_before_long_replays_finish(self):
        state = robustness_state(None, [], {}, STRATEGIES, None)
        self.assertEqual(state["periods"], [])
        self.assertTrue(state["pending"])
        self.assertIsNone(state["verdict"])


class ComputeTest(unittest.TestCase):
    def test_demo_end_to_end_and_table(self):
        feed = DemoFeed(seed=42, clock=lambda: NOW)
        state = compute(feed, ["BTC", "GOLD"], STRATEGIES, 10_000, 0.0026, 0.0005, clock=lambda: NOW)
        self.assertEqual([p["timeframe"] for p in state["periods"]], ["15m"] + list(HISTORY_TIMEFRAMES))
        self.assertEqual(state["errors"], {})
        self.assertFalse(state["pending"])
        table = format_table(state, demo=True)
        self.assertIn("Buy & hold", table)
        self.assertIn("1.5 years", table)
        self.assertIn("DEMO", table)
        self.assertIn("Worst fall over", table)
        self.assertNotIn("The paper fund trades", table)
        self.assertIn("The paper fund trades the 1d row", format_table(state, traded="1d"))


if __name__ == "__main__":
    unittest.main()

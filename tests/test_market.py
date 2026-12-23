"""Market data parsing, fallback and the demo feed (offline, against captured responses)."""

import unittest
import urllib.error
from unittest import mock

from support import T0, load_fixture

from hedgefund import market
from hedgefund.market import (
    parse_binance_klines,
    CLOSE_MARGIN_SECONDS, DAY, DEMO_HISTORY_BARS, SYMBOLS, TIMEFRAME, DemoFeed, FeedError, MarketFeed,
    closed_candles, describe_error, parse_coinbase_candles, parse_kraken_ohlc, parse_kraken_ticker,
    parse_swissquote, parse_twelvedata, quote_from_candles,
)


class KrakenParsingTest(unittest.TestCase):
    def test_ohlc_uses_renamed_key_and_drops_forming_candle(self):
        payload = load_fixture("kraken_ohlc_xbtusd.json")
        rows = payload["result"]["XXBTZUSD"]
        candles = parse_kraken_ohlc(payload)
        self.assertEqual(len(candles), len(rows) - 1)
        self.assertEqual(candles[-1].t, payload["result"]["last"])  # newest CLOSED candle
        self.assertNotIn(rows[-1][0], [c.t for c in candles])
        first = candles[0]
        self.assertEqual(first.t, rows[0][0])
        self.assertAlmostEqual(first.o, float(rows[0][1]))
        self.assertAlmostEqual(first.c, float(rows[0][4]))
        self.assertAlmostEqual(first.v, float(rows[0][6]))  # volume, not vwap
        self.assertTrue(all(b.t - a.t == TIMEFRAME for a, b in zip(candles, candles[1:])))

    def test_ohlc_other_pairs(self):
        self.assertEqual(len(parse_kraken_ohlc(load_fixture("kraken_ohlc_ethusd.json"))), 720)
        self.assertEqual(len(parse_kraken_ohlc(load_fixture("kraken_ohlc_paxgusd.json"))), 720)

    def test_error_array_is_a_failure(self):
        with self.assertRaisesRegex(FeedError, "Unknown asset pair"):
            parse_kraken_ohlc(load_fixture("kraken_error.json"))
        with self.assertRaises(FeedError):
            parse_kraken_ticker(load_fixture("kraken_error.json"), SYMBOLS.values(), 0)

    def test_ticker_maps_renamed_and_plain_keys(self):
        quotes = parse_kraken_ticker(load_fixture("kraken_ticker.json"), SYMBOLS.values(), 123.0)
        self.assertEqual(set(quotes), {"BTC", "ETH", "SOL", "GOLD"})
        self.assertAlmostEqual(quotes["BTC"].price, 47151.8)
        self.assertAlmostEqual(quotes["BTC"].open, 45700.1)
        self.assertAlmostEqual(quotes["ETH"].price, 1561.35)
        self.assertAlmostEqual(quotes["GOLD"].price, 3634.78)
        self.assertEqual(quotes["SOL"].t, 123.0)
        self.assertAlmostEqual(quotes["BTC"].change_pct, (47151.8 / 45700.1 - 1) * 100)

    def test_ticker_accepts_requested_altname_as_key(self):
        payload = {"error": [], "result": {"XBTUSD": {"c": ["50000.0", "1"], "o": "49000.0"}}}
        quotes = parse_kraken_ticker(payload, SYMBOLS.values(), 0)
        self.assertEqual(list(quotes), ["BTC"])
        self.assertAlmostEqual(quotes["BTC"].price, 50000.0)


class OtherSourcesTest(unittest.TestCase):
    def test_coinbase_column_order_and_newest_first(self):
        payload = load_fixture("coinbase_candles_btc.json")
        candles = parse_coinbase_candles(payload)
        self.assertEqual([c.t for c in candles], sorted(row[0] for row in payload))
        newest = payload[0]  # [time, low, high, open, close, volume]
        last = candles[-1]
        self.assertEqual(last.t, newest[0])
        self.assertAlmostEqual(last.l, newest[1])
        self.assertAlmostEqual(last.h, newest[2])
        self.assertAlmostEqual(last.o, newest[3])
        self.assertAlmostEqual(last.c, newest[4])
        self.assertAlmostEqual(last.v, newest[5])

    def test_coinbase_forming_candle_dropped_by_closed_candles(self):
        candles = parse_coinbase_candles(load_fixture("coinbase_candles_btc.json"))
        newest = candles[-1].t
        closed = closed_candles(candles, now=newest + 60)
        self.assertEqual(closed[-1].t, newest - TIMEFRAME)
        self.assertEqual(closed_candles(candles, now=newest + TIMEFRAME)[-1].t, newest - TIMEFRAME)  # clock margin
        self.assertEqual(closed_candles(candles, now=newest + TIMEFRAME + CLOSE_MARGIN_SECONDS)[-1].t, newest)

    def test_coinbase_maintenance_message(self):
        with self.assertRaisesRegex(FeedError, "maintenance"):
            parse_coinbase_candles(load_fixture("coinbase_maintenance.json"))

    def test_swissquote_mid_and_staleness(self):
        payload = load_fixture("swissquote_xauusd.json")
        quoted_at = payload[0]["ts"] / 1000
        fresh = parse_swissquote(payload, now=quoted_at + 60)
        self.assertAlmostEqual(fresh.price, (3657.514 + 3658.176) / 2)
        self.assertAlmostEqual(fresh.t, quoted_at)
        self.assertFalse(fresh.stale)
        self.assertTrue(parse_swissquote(payload, now=quoted_at + 3601).stale)
        with self.assertRaises(FeedError):
            parse_swissquote([], now=0)

    def test_twelvedata_oldest_first_in_utc(self):
        candles = parse_twelvedata(load_fixture("twelvedata_xauusd.json"))
        self.assertEqual(len(candles), 3)
        self.assertEqual(candles[0].t, 1797628500)  # 2026-12-18 21:15:00 UTC
        self.assertEqual(candles[-1].t - candles[0].t, 2 * TIMEFRAME)
        self.assertAlmostEqual(candles[-1].c, 3658.0)
        with self.assertRaisesRegex(FeedError, "demo"):
            parse_twelvedata(load_fixture("twelvedata_error.json"))

    def test_quote_from_candles_uses_day_old_open(self):
        candles = parse_coinbase_candles(load_fixture("coinbase_candles_btc.json"))
        quote = quote_from_candles(candles, now=candles[-1].t + 100)
        self.assertAlmostEqual(quote.price, candles[-1].c)
        self.assertAlmostEqual(quote.open, candles[0].o)  # fixture spans less than a day


class HttpTest(unittest.TestCase):
    def test_timeout_and_user_agent(self):
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b'{"ok": true}'
        with mock.patch.object(market.urllib.request, "urlopen", return_value=response) as urlopen:
            self.assertEqual(market.http_get_json("https://example.invalid/x"), {"ok": True})
        request = urlopen.call_args[0][0]
        self.assertEqual(urlopen.call_args[1]["timeout"], 10)
        self.assertEqual(request.get_header("User-agent"), f"mini-hedge-fund/{market.__version__}")

    def test_failures_become_feed_errors(self):
        with mock.patch.object(market.urllib.request, "urlopen", side_effect=TimeoutError()):
            with self.assertRaisesRegex(FeedError, "timed out"):
                market.http_get_json("https://example.invalid/x")

    def test_no_connection_is_a_plain_sentence(self):
        """Regression: the raw '[WinError 10061] No connection could be made...' text reached the page."""
        refused = urllib.error.URLError(ConnectionRefusedError(10061, "No connection could be made"))
        self.assertEqual(describe_error(refused), "can't connect")


class FakeHttp:
    """Answers MarketFeed requests from fixtures; ``kraken_down`` makes Kraken time out and
    ``ohlc_down`` makes only Kraken's candle endpoint fail."""

    def __init__(self):
        self.kraken_down = False
        self.ohlc_down = False
        self.coinbase_down = False
        self.binance_down = True  # off unless a test turns it on, so the Kraken/Coinbase tests stay as they were
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        if "kraken" in url:
            if self.kraken_down or (self.ohlc_down and "OHLC" in url):
                raise FeedError("EGeneral:Too many requests")
            return load_fixture("kraken_ticker.json" if "Ticker" in url else "kraken_ohlc_xbtusd.json")
        if "coinbase" in url:
            if self.coinbase_down:
                raise FeedError("HTTP 503")
            return load_fixture("coinbase_candles_btc.json")
        if "binance" in url:
            if self.binance_down:
                raise FeedError("can't connect")
            return load_fixture("binance_klines_btc.json")
        if "swissquote" in url:
            return load_fixture("swissquote_xauusd.json")
        raise AssertionError(url)


class MarketFeedTest(unittest.TestCase):
    def setUp(self):
        self.http = FakeHttp()
        self.now = load_fixture("coinbase_candles_btc.json")[0][0] + 120
        self.feed = MarketFeed(fetch_json=self.http, clock=lambda: self.now)

    def test_one_ticker_request_for_all_symbols(self):
        quotes, errors = self.feed.quotes(["BTC", "ETH", "SOL", "GOLD"])
        self.assertEqual(errors, {})
        self.assertEqual(len(quotes), 4)
        self.assertEqual(len(self.http.urls), 1)
        self.assertIn("XBTUSD,ETHUSD,SOLUSD,PAXGUSD", self.http.urls[0])

    def test_missing_symbol_fails_alone(self):
        payload = load_fixture("kraken_ticker.json")
        del payload["result"]["SOLUSD"]
        feed = MarketFeed(fetch_json=lambda url: payload, clock=lambda: 0)
        quotes, errors = feed.quotes(["BTC", "SOL"])
        self.assertEqual(set(quotes), {"BTC"})
        self.assertIn("SOL", errors)

    def test_coinbase_fallback_after_three_kraken_failures_and_back(self):
        self.http.kraken_down = True
        for attempt in range(2):
            quotes, errors = self.feed.quotes(["BTC", "GOLD"])
            self.assertEqual(quotes, {})
            self.assertEqual(self.feed.source("BTC"), "kraken")
        quotes, errors = self.feed.quotes(["BTC", "GOLD"])
        self.assertEqual(self.feed.source("BTC"), "coinbase")
        self.assertIn("BTC", quotes)  # served by Coinbase
        self.assertIn("GOLD", errors)  # PAXG has no Coinbase fallback
        self.assertEqual(self.feed.source("GOLD"), "kraken")
        self.assertIn("switched to Coinbase", self.feed.drain_events()[0][1])
        candles = self.feed.candles("BTC")
        self.assertTrue(candles and candles[-1].t + TIMEFRAME <= self.now)

        self.http.kraken_down = False
        quotes, errors = self.feed.quotes(["BTC", "GOLD"])
        self.assertEqual(errors, {})
        self.assertEqual(self.feed.source("BTC"), "kraken")
        self.assertIn("back on Kraken", self.feed.drain_events()[0][1])

    def test_candle_failure_is_labelled(self):
        self.http.kraken_down = True
        with self.assertRaisesRegex(FeedError, "Kraken: EGeneral:Too many requests"):
            self.feed.candles("GOLD")

    def test_candles_fall_back_when_only_ohlc_fails(self):
        """Regression: each ticker success reset the shared counter, so OHLC-only failures never fell back."""
        self.http.ohlc_down = True
        for _ in range(2):
            self.assertIn("BTC", self.feed.quotes(["BTC"])[0])
            with self.assertRaises(FeedError):
                self.feed.candles("BTC")
        self.feed.quotes(["BTC"])
        candles = self.feed.candles("BTC")  # third failure: Coinbase candles
        self.assertTrue(candles)
        self.assertTrue(any("coinbase" in url for url in self.http.urls))
        self.assertEqual(self.feed.source("BTC"), "coinbase")
        self.assertIn("using Coinbase candles", self.feed.drain_events()[0][1])
        self.http.ohlc_down = False
        self.feed.candles("BTC")
        self.assertEqual(self.feed.source("BTC"), "kraken")
        self.assertIn("back on Kraken", self.feed.drain_events()[0][1])

    def test_stale_coinbase_page_is_refused(self):
        """Regression: a CDN-cached Coinbase page hours old was traded as a live price."""
        self.now += 2 * 3600  # the fixture's newest candle is now over two hours old
        self.http.kraken_down = True
        for _ in range(3):
            quotes, errors = self.feed.quotes(["BTC"])
        self.assertEqual(quotes, {})
        self.assertIn("Coinbase: stale data", errors["BTC"])
        with self.assertRaisesRegex(FeedError, "stale data"):
            self.feed.candles("BTC")

    def test_binance_serves_at_once_when_kraken_and_coinbase_fail_then_steps_aside(self):
        self.http.kraken_down = self.http.coinbase_down = True
        self.http.binance_down = False
        quotes, errors = self.feed.quotes(["BTC", "GOLD"])
        self.assertEqual(errors, {})
        self.assertEqual(set(quotes), {"BTC", "GOLD"})  # gold has no other backup
        self.assertEqual((self.feed.source("BTC"), self.feed.source("GOLD")), ("binance", "binance"))
        self.assertIn("using Binance prices", self.feed.drain_events()[0][1])
        self.assertIn("symbol=PAXGUSDT", " ".join(self.http.urls))
        candles = self.feed.candles("BTC")
        self.assertTrue(candles and candles[-1].t + TIMEFRAME <= self.now)
        self.http.kraken_down = False
        quotes, errors = self.feed.quotes(["BTC", "GOLD"])
        self.assertEqual(self.feed.source("BTC"), "kraken")
        self.assertTrue(any("off Binance" in message for _, message in self.feed.drain_events()))

    def test_every_source_named_when_all_fail(self):
        self.http.kraken_down = self.http.coinbase_down = True
        quotes, errors = self.feed.quotes(["GOLD"])
        self.assertEqual(errors["GOLD"], "Kraken: EGeneral:Too many requests; Binance: can't connect")
        with self.assertRaisesRegex(FeedError, "^Kraken: .*; Binance: can't connect$"):
            self.feed.candles("BTC")

    def test_binance_rows_and_errors(self):
        rows = load_fixture("binance_klines_btc.json")
        candles = parse_binance_klines(rows, TIMEFRAME, self.now)
        self.assertEqual([c.t for c in candles], sorted(c.t for c in candles))
        self.assertTrue(all(c.t + TIMEFRAME <= self.now for c in candles))
        self.assertLess(len(candles), len(rows))  # the forming candle is dropped
        with self.assertRaisesRegex(FeedError, "Invalid symbol"):
            parse_binance_klines({"code": -1121, "msg": "Invalid symbol."}, TIMEFRAME, self.now)

    def test_reference_only_for_gold(self):
        self.assertIsNone(self.feed.reference("BTC"))
        self.assertGreater(self.feed.reference("GOLD").price, 3000)

    def test_twelvedata_replaces_paxg_when_key_set(self):
        feed = MarketFeed(twelve_data_key="k", fetch_json=lambda url: load_fixture("twelvedata_xauusd.json"),
                          clock=lambda: 1797628500 + 3 * TIMEFRAME + 60)
        self.assertEqual(feed.source("GOLD"), "twelvedata")
        self.assertEqual(feed.display("GOLD"), "Gold (XAU/USD)")
        self.assertEqual(len(feed.candles("GOLD")), 3)
        quotes, errors = feed.quotes(["GOLD"])
        self.assertAlmostEqual(quotes["GOLD"].price, 3658.0)

    def test_twelvedata_cache_never_turns_a_forming_candle_into_a_closed_one(self):
        """Regression: rows cached at 17:58 were judged against 18:00:30, promoting the forming bar."""
        requests, now = [], [1797628500 + 2 * TIMEFRAME + 780]  # 13 minutes into the newest row
        feed = MarketFeed(twelve_data_key="k", clock=lambda: now[0],
                          fetch_json=lambda url: requests.append(url) or load_fixture("twelvedata_xauusd.json"))
        self.assertEqual(len(feed.candles("GOLD")), 2)
        now[0] += 60  # same 15 minutes: served from the cache, still closed as of the fetch
        self.assertEqual((len(feed.candles("GOLD")), len(requests)), (2, 1))
        now[0] += 150  # a new 15-minute bucket: always fetched again
        self.assertEqual((len(feed.candles("GOLD")), len(requests)), (3, 2))


class DemoFeedTest(unittest.TestCase):
    def test_deterministic_for_seed_and_clock(self):
        clock = lambda: T0 + 123  # noqa: E731
        first, second = DemoFeed(seed=42, clock=clock), DemoFeed(seed=42, clock=clock)
        self.assertEqual(first.candles("BTC"), second.candles("BTC"))
        self.assertEqual(first.quotes(["ETH"]), second.quotes(["ETH"]))
        self.assertNotEqual(DemoFeed(seed=7, clock=clock).candles("BTC"), first.candles("BTC"))

    def test_history_is_closed_candles_and_moves_with_time(self):
        now = [T0 + 10]
        feed = DemoFeed(clock=lambda: now[0])
        candles = feed.candles("SOL")
        self.assertEqual(len(candles), DEMO_HISTORY_BARS)
        self.assertLessEqual(candles[-1].t + TIMEFRAME, now[0])
        self.assertTrue(all(c.l <= min(c.o, c.c) and c.h >= max(c.o, c.c) for c in candles))
        self.assertTrue(all(a.c == b.o for a, b in zip(candles, candles[1:])))
        now[0] += TIMEFRAME
        later = feed.candles("SOL")
        self.assertEqual(later[-1].t, candles[-1].t + TIMEFRAME)
        self.assertEqual(later[:-1], candles[1:])
        quotes, errors = feed.quotes(["SOL", "GOLD"])
        self.assertEqual(errors, {})
        self.assertGreater(quotes["GOLD"].price, 0)
        self.assertEqual(feed.source("SOL"), "demo")
        self.assertIsNone(feed.reference("GOLD"))

    def test_restarted_demo_shows_the_price_of_now(self):
        """Regression: every restart replayed the same path, so a resumed demo fund never moved."""
        def price_at(t):
            return DemoFeed(clock=lambda: t).quotes(["BTC"])[0]["BTC"].price
        self.assertEqual(price_at(T0 + 30), price_at(T0 + 30))
        self.assertEqual(len({round(price_at(T0 + 30 + days * DAY), 6) for days in (0, 1, 3)}), 3)
        today = DemoFeed(clock=lambda: T0 + 30).candles("BTC")
        tomorrow = DemoFeed(clock=lambda: T0 + 30 + DAY).candles("BTC")
        overlap = {c.t: c for c in tomorrow}
        self.assertTrue(all(overlap[c.t] == c for c in today if c.t in overlap))  # no seam in stored history


if __name__ == "__main__":
    unittest.main()

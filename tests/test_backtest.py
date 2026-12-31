"""The 7-day replay: deterministic on real captured candles and driven by the live Portfolio."""

import unittest
from unittest import mock

from support import load_fixture, make_candles

from hedgefund import backtest
from hedgefund.backtest import run_backtest, trade_closed_candle, verdict
from hedgefund.market import parse_kraken_ohlc
from hedgefund.portfolio import Portfolio, iso
from hedgefund.strategies import CLASSIC as STRATEGIES, MeanReversion

WARMUP = 3 * max(strategy.warmup for strategy in STRATEGIES)  # 153 candles before the first replayed bar


def fixture_candles():
    return {
        "BTC": parse_kraken_ohlc(load_fixture("kraken_ohlc_xbtusd.json")),
        "ETH": parse_kraken_ohlc(load_fixture("kraken_ohlc_ethusd.json")),
        "GOLD": parse_kraken_ohlc(load_fixture("kraken_ohlc_paxgusd.json")),
    }


class BacktestTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.candles = fixture_candles()
        cls.times = sorted({c.t for cs in cls.candles.values() for c in cs})
        cls.result = run_backtest(cls.candles, STRATEGIES, 10_000)

    def test_shape_matches_state_json(self):
        result = self.result
        self.assertEqual(result["bars"], len(self.times) - WARMUP)  # 720 Kraken candles: about 6 days
        self.assertEqual(result["timeframe"], "15m")
        self.assertTrue(result["from"].endswith("Z") and result["to"].endswith("Z"))
        self.assertEqual(set(result["account"]), {"return_pct", "max_drawdown_pct", "trades", "split"})
        self.assertEqual([row["id"] for row in result["strategies"]], ["trend", "meanrev"])
        for row in result["strategies"]:
            self.assertEqual(set(row), {"id", "return_pct", "trades", "win_rate", "max_drawdown_pct", "split", "bar_drift"})
            self.assertLessEqual(row["max_drawdown_pct"], 0)
        self.assertLessEqual(len(result["equity_curve"]), 500)
        self.assertEqual(set(result["equity_curve"][0]), {"t", "equity", "benchmark"})
        self.assertRegex(result["verdict"], r"^Over the last 6 days the fund returned [+-]\d+\.\d\d% "
                                            r"vs buy-and-hold [+-]\d+\.\d\d%\.$")
        self.assertEqual(result["account"]["trades"], sum(row["trades"] for row in result["strategies"]))
        self.assertGreater(result["account"]["trades"], 0)

    def test_deterministic(self):
        self.assertEqual(run_backtest(fixture_candles(), STRATEGIES, 10_000), self.result)

    def test_benchmark_return_from_first_and_last_closes(self):
        replay_start = self.times[-self.result["bars"]]
        growth = 0.0
        for candles in self.candles.values():
            first = next(c for c in candles if c.t == replay_start)
            growth += candles[-1].c / first.c / 3
        expected = (growth / (1.0026 * 1.0005) - 1) * 100
        self.assertAlmostEqual(self.result["benchmark_return_pct"], round(expected, 2), places=2)

    def test_uses_the_live_portfolio_and_decision_path(self):
        with mock.patch.object(Portfolio, "buy", autospec=True, side_effect=Portfolio.buy) as buy, \
                mock.patch.object(backtest, "trade_closed_candle", wraps=trade_closed_candle) as decide:
            result = run_backtest(self.candles, STRATEGIES, 10_000)
        self.assertGreater(buy.call_count, 0)
        self.assertEqual(decide.call_count, self.result["bars"] * 3)
        self.assertEqual(result, self.result)

    def test_first_replayed_bar_has_settled_history(self):
        """Regression: with 719 Kraken candles the replay began after only 47, below the trend warm-up."""
        self.assertEqual(self.result["from"], iso(self.times[WARMUP]))
        full = run_backtest({"BTC": make_candles([100.0 + i % 7 for i in range(WARMUP + 700)])}, STRATEGIES, 1_000)
        self.assertEqual(full["bars"], 672)  # with enough history the full 7 days are replayed

    def test_empty_input(self):
        self.assertIsNone(run_backtest({}, STRATEGIES, 10_000))
        self.assertIsNone(run_backtest({"BTC": []}, STRATEGIES, 10_000))

    def test_short_history_still_runs(self):
        result = run_backtest({"BTC": make_candles([100.0] * 30)}, STRATEGIES, 1_000)
        self.assertEqual(result["bars"], 30)
        self.assertEqual(result["account"]["trades"], 0)
        self.assertIn("8 hours", result["verdict"])

    def test_one_decision_per_candle(self):
        portfolio = Portfolio(1_000, ["meanrev"], ["BTC"])
        dip = make_candles([100.0] * 19 + [90.0])
        trades = trade_closed_candle(portfolio, [MeanReversion()], "BTC", dip, 90.0, 1)
        self.assertEqual([t.side for t in trades], ["buy"])
        self.assertEqual(trade_closed_candle(portfolio, [MeanReversion()], "BTC", dip, 90.0, 2), [])


class VerdictTest(unittest.TestCase):
    def test_wording(self):
        self.assertEqual(verdict(1.8, -0.6, 7 * 86_400),
                         "Over the last 7 days the fund returned +1.80% vs buy-and-hold -0.60%.")
        self.assertIn("1 day ", verdict(0, 0, 86_400))
        self.assertIn("3 hours", verdict(0, 0, 3 * 3600))


if __name__ == "__main__":
    unittest.main()


class IndependentCheckTest(unittest.TestCase):
    """A rule that buys every market at once and never sells must end exactly where holding does, on real
    Kraken candles: the replay's trading, fees and slippage checked against the yardstick's own sums."""

    def test_buy_once_and_hold_matches_holding(self):
        from hedgefund.strategies import Signal, Strategy

        class BuyAndKeep(Strategy):
            id = "keep"
            name = "Buy and keep"
            params = {}
            warmup = 1

            def signal(self, candles, in_position):
                return None if in_position else Signal("buy", "always in")

        candles = fixture_candles()
        result = run_backtest(candles, [BuyAndKeep()], 10_000)
        keep = result["strategies"][0]
        self.assertEqual(keep["trades"], 3)  # one buy per market, never a sell
        self.assertLessEqual(abs(keep["return_pct"] - result["benchmark_return_pct"]), 0.011)
        self.assertLessEqual(abs(result["account"]["return_pct"] - result["benchmark_return_pct"]), 0.011)

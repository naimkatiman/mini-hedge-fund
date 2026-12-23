"""Indicator math and the built-in strategies' entry, exit and stop rules."""

import math
import unittest
from types import SimpleNamespace

from support import make_candles

from hedgefund.strategies import (
    CLASSIC as STRATEGIES, MeanReversion, Signal, Strategy, TrendFollowing, atr, ema_series, format_price, sma, zscore,
)


def holding(avg_entry=100.0, high_since_entry=100.0):
    """Stand-in for an open Position: truthy, with the fields the stops read."""
    return SimpleNamespace(avg_entry=avg_entry, high_since_entry=high_since_entry)


def first_signal_index(strategy, candles, in_position):
    """Index of the first candle (as the newest closed one) that produces a signal."""
    for end in range(1, len(candles) + 1):
        if strategy.signal(candles[:end], in_position):
            return end - 1
    return None


class IndicatorTest(unittest.TestCase):
    def test_ema_seeded_with_sma(self):
        values = [float(v) for v in range(1, 11)]
        series = ema_series(values, 3)
        self.assertEqual(series[:2], [None, None])
        for index in range(2, 10):  # alpha 0.5 on a straight line lags exactly one step
            self.assertAlmostEqual(series[index], index)
        self.assertEqual(ema_series([1.0, 2.0], 3), [None, None])

    def test_sma(self):
        self.assertAlmostEqual(sma([1, 2, 3, 4, 5], 2), 4.5)
        self.assertIsNone(sma([1, 2], 3))

    def test_zscore(self):
        self.assertAlmostEqual(zscore([1, 2, 3, 4, 5], 5), 2 / math.sqrt(2))
        self.assertAlmostEqual(zscore([9, 9, 1, 2, 3, 4, 5], 5), 2 / math.sqrt(2))  # only the window counts
        self.assertIsNone(zscore([100.0] * 20, 20))  # zero deviation is guarded
        self.assertIsNone(zscore([1, 2], 5))

    def test_atr(self):
        candles = make_candles([100.0] * 20)
        expected = 100 * 1.001 - 100 * 0.999
        self.assertAlmostEqual(atr(candles, 14), expected)
        self.assertIsNone(atr(candles[:14], 14))

    def test_format_price(self):
        self.assertEqual(format_price(47210.4), "47,210")
        self.assertEqual(format_price(57.934), "57.93")
        self.assertEqual(format_price(0.43219), "0.4322")


class TrendFollowingTest(unittest.TestCase):
    def setUp(self):
        self.strategy = TrendFollowing()
        down_then_up = [200 - i for i in range(60)] + [140 + 3 * i for i in range(40)]
        self.rising = make_candles(down_then_up)
        up_then_down = [100 + i for i in range(60)] + [160 - 3 * i for i in range(40)]
        self.falling = make_candles(up_then_down)

    def crossing_index(self, candles, upward):
        closes = [c.c for c in candles]
        fast, slow = ema_series(closes, 20), ema_series(closes, 50)
        for i in range(50, len(closes)):
            before, now = fast[i - 1] - slow[i - 1], fast[i] - slow[i]
            if (before <= 0 < now) if upward else (before >= 0 > now):
                return i
        self.fail("no crossing in test data")

    def test_buys_exactly_on_the_upward_cross(self):
        index = self.crossing_index(self.rising, upward=True)
        self.assertEqual(first_signal_index(self.strategy, self.rising, False), index)
        signal = self.strategy.signal(self.rising[:index + 1], False)
        self.assertEqual(signal.action, "buy")
        self.assertIn("EMA 20 crossed above EMA 50", signal.reason)

    def test_no_buy_while_holding_and_no_sell_while_flat(self):
        index = self.crossing_index(self.rising, upward=True)
        self.assertIsNone(self.strategy.signal(self.rising[:index + 1], holding(high_since_entry=0)))
        down = self.crossing_index(self.falling, upward=False)
        self.assertIsNone(self.strategy.signal(self.falling[:down + 1], False))

    def test_sells_on_the_downward_cross(self):
        index = self.crossing_index(self.falling, upward=False)
        trend = TrendFollowing(atr_stop=0)  # isolate the crossover rule
        self.assertEqual(first_signal_index(trend, self.falling, holding()), index)
        self.assertIn("crossed below", trend.signal(self.falling[:index + 1], holding()).reason)

    def test_trailing_stop(self):
        candles = make_candles([100.0] * 60)
        far_below_high = holding(high_since_entry=110.0)
        signal = self.strategy.signal(candles, far_below_high)
        self.assertEqual(signal.action, "sell")
        self.assertIn("trailing stop", signal.reason)
        self.assertIsNone(self.strategy.signal(candles, holding(high_since_entry=100.1)))
        self.assertIsNone(TrendFollowing(atr_stop=0).signal(candles, far_below_high))

    def test_warmup(self):
        self.assertEqual(self.strategy.warmup, 51)
        self.assertIsNone(self.strategy.signal(self.rising[:50], False))
        self.assertEqual(self.strategy.indicators(self.rising[:10]), {"ema_fast": None, "ema_slow": None})


class MeanReversionTest(unittest.TestCase):
    def setUp(self):
        self.strategy = MeanReversion()

    def test_buys_on_deep_dip(self):
        signal = self.strategy.signal(make_candles([100.0] * 19 + [90.0]), False)
        self.assertEqual(signal.action, "buy")
        self.assertIn("z-score -4.36", signal.reason)
        self.assertIsNone(self.strategy.signal(make_candles([100.0] * 19 + [99.9]), holding(99.0)))

    def test_no_signal_on_flat_prices(self):
        candles = make_candles([100.0] * 30)
        self.assertIsNone(self.strategy.signal(candles, False))
        self.assertIsNone(self.strategy.signal(candles, holding(99.0)))
        self.assertIsNone(self.strategy.indicators(candles)["zscore"])

    def test_sells_when_back_at_mean(self):
        closes = [100.0, 99.0] * 10 + [100.0]
        signal = self.strategy.signal(make_candles(closes), holding(98.0))
        self.assertEqual(signal.action, "sell")
        self.assertIn("reverted to mean", signal.reason)

    def test_sells_when_overshooting(self):
        signal = self.strategy.signal(make_candles([100.0] * 19 + [110.0]), holding(99.0))
        self.assertIn("overshot", signal.reason)

    def test_stop_loss_four_percent(self):
        closes = [100.0] * 19 + [95.0]
        signal = self.strategy.signal(make_candles(closes), holding(avg_entry=99.5))
        self.assertEqual(signal.action, "sell")
        self.assertIn("stop-loss", signal.reason)
        self.assertIsNone(self.strategy.signal(make_candles([100.0] * 19 + [96.0]), holding(avg_entry=99.5)))


class RegistryTest(unittest.TestCase):
    def test_registry(self):
        ids = [s.id for s in STRATEGIES]
        self.assertEqual(ids, ["trend", "meanrev"])
        for strategy in STRATEGIES:
            self.assertTrue(strategy.name and strategy.description.endswith("."))

    def test_signal_validates_action(self):
        with self.assertRaises(ValueError):
            Signal("short", "no shorting")

    def test_params_override_and_unknown_param(self):
        self.assertEqual(TrendFollowing(fast=10).params["fast"], 10)
        self.assertEqual(TrendFollowing().params["fast"], 20)
        with self.assertRaises(ValueError):
            MeanReversion(lookback=3)

    def test_readme_style_custom_strategy(self):
        class Breakout(Strategy):
            id = "breakout"
            name = "Breakout"
            description = "Buys above the 5-candle high."
            warmup = 6
            params = {"lookback": 5}

            def signal(self, candles, in_position):
                n = self.params["lookback"]
                last, window = candles[-1].c, [c.c for c in candles[-n - 1:-1]]
                if not in_position and last > max(window):
                    return Signal(action="buy", reason="breakout")
                return None

        strategy = Breakout()
        self.assertEqual(strategy.signal(make_candles([1.0] * 5 + [2.0]), False).action, "buy")
        self.assertEqual(strategy.indicators([]), {})


if __name__ == "__main__":
    unittest.main()

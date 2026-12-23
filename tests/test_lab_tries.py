"""The lab counts the settings tried on the same prices and lowers its verdict for keeping the best."""

import math
import random
import unittest

import support  # noqa: F401  (puts the project on sys.path)

from hedgefund.lab import count_tries, run_lab
from hedgefund.luck import best_of
from hedgefund.market import DAY, Candle


def random_walk(seed, days=500, vol=0.03):
    """Prices with no trend at all: any rule that 'wins' here won by luck."""
    rng, price, out = random.Random(seed), 100.0, []
    start = 1_700_006_400 - 1_700_006_400 % DAY
    for i in range(days):
        before = price
        price *= math.exp(rng.gauss(-0.5 * vol * vol, vol))
        out.append(Candle(start + i * DAY, before, max(before, price) * 1.01, min(before, price) * 0.99, price, 1.0))
    return {"BTC": out}


class TriesTest(unittest.TestCase):
    def test_counting_and_wording(self):
        candles, tried = random_walk(1), {}
        first = count_tries(run_lab(candles, "trend1d", {"fast": 10, "slow": 30}, 10_000, 0.0026, 0.0005), tried)
        self.assertEqual(first["tries"], 1)
        again = count_tries(run_lab(candles, "trend1d", {"fast": 10, "slow": 30}, 10_000, 0.0026, 0.0005), tried)
        self.assertEqual(again["tries"], 1)  # the same settings twice are one try
        other = count_tries(run_lab(candles, "trend1d", {"fast": 12, "slow": 40}, 10_000, 0.0026, 0.0005), tried)
        self.assertEqual(other["tries"], 2)
        self.assertRegex(other["luck_text"], r"^(Best|One) of 2 tries on these prices")

    def test_a_result_that_rounds_to_zero_is_not_called_a_loss_or_a_gain(self):
        def said(mine):
            result = {"settings": {"fast": 10}, "periods": [{"yours": {"return_pct": mine}}], "luck_single": 0.4}
            return count_tries(result, {})["luck_text"]

        for mine in (0.0, 0.04, -0.04):  # no trades at all, a tiny gain and a tiny loss
            self.assertEqual(said(mine), "One try on these prices. They ended about where they started (0.0%), "
                                         "which is too little to tell apart from luck.", mine)
        self.assertIn("They lost money", said(-0.06))
        self.assertIn("about 40% of the time", said(0.06))

    def test_best_of_twenty_on_random_prices_reads_as_luck(self):
        for seed in (3, 4):
            candles, tried, best = random_walk(seed), {}, None
            rng = random.Random(seed)
            for _ in range(20):
                fast = rng.randint(3, 40)
                result = count_tries(run_lab(candles, "trend1d", {"fast": fast, "slow": rng.randint(fast + 5, 120)},
                                             10_000, 0.0026, 0.0005), tried)
                if best is None or result["periods"][0]["yours"]["return_pct"] > best["periods"][0]["yours"]["return_pct"]:
                    best = result
            made_money = best["periods"][0]["yours"]["return_pct"] > 0
            self.assertTrue(not made_money or best_of(best["luck_single"], 20) >= 0.05, seed)

    def test_best_of_math(self):
        self.assertAlmostEqual(best_of(0.05, 1), 0.05)
        self.assertAlmostEqual(best_of(0.05, 14), 1 - 0.95 ** 14)
        self.assertGreater(best_of(0.01, 20), 0.18)


if __name__ == "__main__":
    unittest.main()

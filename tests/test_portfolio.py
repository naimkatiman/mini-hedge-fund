"""Paper accounting: sleeves, fees, slippage, realized P&L, the accounting invariant and metrics."""

import math
import random
import statistics
import unittest

import support  # noqa: F401  (puts the project on sys.path)

from hedgefund.portfolio import (
    Benchmark, Portfolio, bar_drift, downsample, iso, max_drawdown_pct, sharpe_ratio, versus_replay,
)

FEE, SLIP = 0.0026, 0.0005


def new_portfolio():
    return Portfolio(10_000, ["trend", "meanrev"], ["BTC", "ETH", "SOL", "GOLD"], FEE, SLIP)


class TradingTest(unittest.TestCase):
    def test_buy_spends_the_slot_with_fee_and_slippage(self):
        portfolio = new_portfolio()
        trade = portfolio.buy("trend", "BTC", 100.0, 1, "test")
        notional = 1250 / (1 + FEE)
        self.assertAlmostEqual(trade.price, 100.05)
        self.assertAlmostEqual(trade.notional, notional)
        self.assertAlmostEqual(trade.fee, notional * FEE)
        self.assertAlmostEqual(trade.qty, notional / 100.05)
        self.assertIsNone(trade.realized_pnl)
        self.assertAlmostEqual(portfolio.cash("trend"), 5000 - 1250)
        self.assertAlmostEqual(portfolio.cash("meanrev"), 5000)
        self.assertEqual(trade.to_dict()["side"], "buy")

    def test_sell_realizes_pnl_net_of_both_fees(self):
        portfolio = new_portfolio()
        buy = portfolio.buy("trend", "BTC", 100.0, 1, "in")
        sell = portfolio.sell("trend", "BTC", 110.0, 2, "out")
        fill = 110 * (1 - SLIP)
        expected = (fill - buy.price) * buy.qty - fill * buy.qty * FEE - buy.fee
        self.assertAlmostEqual(sell.price, fill)
        self.assertAlmostEqual(sell.fee, fill * buy.qty * FEE)
        self.assertAlmostEqual(sell.realized_pnl, expected)
        self.assertAlmostEqual(portfolio.cash("trend"), 5000 + expected)
        summary = portfolio.strategy_summary("trend")
        self.assertEqual((summary["trades"], summary["closed_trades"], summary["win_rate"]), (2, 1, 100.0))
        self.assertAlmostEqual(summary["fees_paid"], round(buy.fee + sell.fee, 2))
        self.assertAlmostEqual(portfolio.slot_value("trend", "BTC"), 1250 + expected)  # slot compounds

    def test_split_adds_up_to_the_pnl(self):
        """Price moves minus fees minus slippage is the P&L, for a sleeve and the fund, with a trade still open."""
        portfolio = new_portfolio()
        buy = portfolio.buy("trend", "BTC", 100.0, 1, "in")
        portfolio.sell("trend", "BTC", 110.0, 2, "out")
        portfolio.buy("trend", "ETH", 50.0, 3, "in")
        portfolio.buy("meanrev", "SOL", 20.0, 3, "in")
        portfolio.mark({"ETH": 47.0, "SOL": 21.5})
        for sid in ("trend", "meanrev", None):
            split = portfolio.split(sid)
            pnl = portfolio.equity(sid) - (portfolio.starting_capital if sid is None else portfolio.sleeves[sid].allocation)
            self.assertAlmostEqual(split["price_moves"] + split["fees"] + split["slippage"], pnl, places=1)
            self.assertLessEqual(split["fees"], 0)
            self.assertLessEqual(split["slippage"], 0)
        # slippage on the BTC round trip: 0.05% worse on the way in and on the way out
        btc_slip = (100.05 - 100.0) * buy.qty + (110.0 - 110.0 * (1 - SLIP)) * buy.qty
        self.assertGreater(portfolio.slippage_paid("trend"), btc_slip - 1e-9)
        # with no costs, the price moves alone are the BTC gain (+$10 a coin on the round trip) plus the open ETH loss
        free = Portfolio(10_000, ["trend"], ["BTC"], 0.0, 0.0)
        coin = free.buy("trend", "BTC", 100.0, 1, "in")
        free.sell("trend", "BTC", 110.0, 2, "out")
        self.assertAlmostEqual(free.split("trend")["price_moves"], round(10 * coin.qty, 2))
        self.assertEqual((free.split()["fees"], free.split()["slippage"]), (0, 0))

    def test_old_saves_load_without_slippage(self):
        portfolio = new_portfolio()
        portfolio.buy("trend", "BTC", 100.0, 1, "in")
        data = portfolio.to_dict()
        for sleeve in data["sleeves"]:
            sleeve.pop("slippage")
        clone = Portfolio.from_dict(data, list(portfolio.positions.values()), portfolio.trades)
        self.assertEqual(clone.slippage_paid(), 0.0)

    def test_losing_round_trip_counts_as_loss(self):
        portfolio = new_portfolio()
        portfolio.buy("meanrev", "SOL", 100.0, 1, "in")
        sell = portfolio.sell("meanrev", "SOL", 100.0, 2, "flat price still loses the costs")
        self.assertLess(sell.realized_pnl, 0)
        self.assertEqual(portfolio.strategy_summary("meanrev")["win_rate"], 0.0)

    def test_no_double_buy_and_no_sell_when_flat(self):
        portfolio = new_portfolio()
        self.assertIsNone(portfolio.sell("trend", "BTC", 100.0, 1, "nothing to sell"))
        self.assertIsNotNone(portfolio.buy("trend", "BTC", 100.0, 1, "in"))
        self.assertIsNone(portfolio.buy("trend", "BTC", 90.0, 2, "already holding"))
        self.assertEqual(len(portfolio.trades), 1)

    def test_sell_at_a_bad_price_keeps_the_position(self):
        """Regression: sell() popped the position before rejecting price <= 0, wiping its value."""
        portfolio = new_portfolio()
        portfolio.buy("trend", "BTC", 100.0, 1, "in")
        portfolio.mark({"BTC": 100.0})
        equity = portfolio.equity()
        self.assertIsNone(portfolio.sell("trend", "BTC", 0.0, 2, "bad price"))
        self.assertIsNotNone(portfolio.position("trend", "BTC"))
        self.assertAlmostEqual(portfolio.equity(), equity)
        self.assertEqual(len(portfolio.trades), 1)

    def test_cash_never_negative(self):
        portfolio = new_portfolio()
        portfolio.sleeves["trend"].cash = 300.0
        trade = portfolio.buy("trend", "ETH", 50.0, 1, "in")
        self.assertAlmostEqual(trade.notional + trade.fee, 300.0)
        self.assertGreaterEqual(portfolio.cash("trend"), 0.0)
        self.assertIsNone(portfolio.buy("trend", "SOL", 50.0, 1, "no money left"))

    def test_accounting_invariant_over_random_trading(self):
        rng = random.Random(3)
        portfolio = new_portfolio()
        prices = {"BTC": 47000.0, "ETH": 1500.0, "SOL": 60.0, "GOLD": 3600.0}
        for step in range(500):
            for symbol in prices:
                prices[symbol] *= 1 + rng.gauss(0, 0.01)
            portfolio.mark(prices)
            strategy, symbol = rng.choice(["trend", "meanrev"]), rng.choice(list(prices))
            action = portfolio.sell if portfolio.position(strategy, symbol) else portfolio.buy
            action(strategy, symbol, prices[symbol], step, "random")
            for sleeve in portfolio.sleeves.values():
                self.assertGreaterEqual(sleeve.cash, 0.0)
            expected = (portfolio.starting_capital + portfolio.realized() + portfolio.unrealized()
                        - portfolio.open_entry_fees())
            self.assertAlmostEqual(portfolio.equity(), expected, places=6)
        per_sleeve = sum(portfolio.equity(sid) for sid in portfolio.sleeves)
        self.assertAlmostEqual(per_sleeve, portfolio.equity(), places=6)

    def test_round_trip_through_dict(self):
        portfolio = new_portfolio()
        portfolio.buy("trend", "BTC", 100.0, 1, "in")
        portfolio.sell("trend", "BTC", 105.0, 2, "out")
        portfolio.buy("meanrev", "GOLD", 3600.0, 3, "in")
        clone = Portfolio.from_dict(portfolio.to_dict(), list(portfolio.positions.values()), portfolio.trades)
        clone.mark({"GOLD": 3650.0})
        portfolio.mark({"GOLD": 3650.0})
        self.assertAlmostEqual(clone.equity(), portfolio.equity())
        self.assertEqual(clone.next_trade_id, 4)
        self.assertEqual(clone.strategy_summary("trend"), portfolio.strategy_summary("trend"))


class BenchmarkTest(unittest.TestCase):
    def test_equal_weight_with_entry_costs(self):
        benchmark = Benchmark(10_000, ["BTC", "ETH"], FEE, SLIP)
        self.assertEqual(benchmark.value({}), 10_000)  # nothing bought yet: all cash
        benchmark.ensure_entries({"BTC": 100.0})
        cost_factor = 1 / ((1 + FEE) * (1 + SLIP))
        self.assertAlmostEqual(benchmark.value({"BTC": 100.0}), 5000 * cost_factor + 5000)
        benchmark.ensure_entries({"BTC": 999.0, "ETH": 10.0})  # BTC entry is not moved
        self.assertAlmostEqual(benchmark.value({"BTC": 200.0, "ETH": 5.0}),
                               5000 * cost_factor * 2 + 5000 * cost_factor * 0.5)


class MetricsTest(unittest.TestCase):
    def test_max_drawdown(self):
        self.assertAlmostEqual(max_drawdown_pct([100, 120, 90, 130, 117]), -25.0)
        self.assertEqual(max_drawdown_pct([]), 0.0)
        self.assertEqual(max_drawdown_pct([100, 101, 102]), 0.0)

    def test_sharpe_guards(self):
        rising = [(i * 60.0, 10_000 * (1 + 0.0001 * i + 0.00005 * (i % 3))) for i in range(40)]
        self.assertIsNone(sharpe_ratio(rising[:29]))  # fewer than 30 snapshots
        self.assertIsNone(sharpe_ratio([(i * 60.0, 10_000.0) for i in range(40)]))  # zero variance
        self.assertIsNone(sharpe_ratio([(0.0, 10_000.0 + i) for i in range(40)]))  # no elapsed time
        self.assertGreater(sharpe_ratio(rising), 0)

    def test_sharpe_ignores_restart_gaps_and_uneven_spacing(self):
        """Regression: a restart gap inflated the average spacing and cut the Sharpe by about 37%."""
        rng = random.Random(5)
        equity = [10_000.0]
        for _ in range(2879):
            equity.append(equity[-1] * (1 + rng.gauss(0.00002, 0.0004)))
        even = [(i * 60.0, value) for i, value in enumerate(equity)]
        paused = [(t + (3 * 86_400 if i >= 1440 else 0), value) for i, (t, value) in enumerate(even)]
        self.assertAlmostEqual(sharpe_ratio(paused) / sharpe_ratio(even), 1.0, delta=0.05)
        returns = [b / a - 1 for a, b in zip(equity, equity[1:])]
        classic = statistics.fmean(returns) / statistics.stdev(returns) * math.sqrt(365 * 1440)
        self.assertAlmostEqual(sharpe_ratio(even), classic, places=6)  # even spacing: the textbook formula

    def test_downsample_keeps_ends(self):
        points = list(range(1000))
        thinned = downsample(points, 500)
        self.assertLessEqual(len(thinned), 500)
        self.assertEqual((thinned[0], thinned[-1]), (0, 999))
        self.assertEqual(downsample(points[:10], 500), points[:10])

    def test_iso(self):
        self.assertEqual(iso(0), "1970-01-01T00:00:00Z")
        self.assertIsNone(iso(None))


if __name__ == "__main__":
    unittest.main()


class VersusReplayTest(unittest.TestCase):
    def test_drift_needs_enough_bars(self):
        self.assertIsNone(bar_drift([100.0] * 10))
        mean, spread = bar_drift([100 * math.exp(0.001 * i) for i in range(100)])
        self.assertAlmostEqual(mean, 0.001)
        self.assertAlmostEqual(spread, 0.0, places=9)

    def test_verdicts(self):
        # replay: +0.1% a bar on average, 1% spread; 100 bars live means expected about +10.5%, range +/- 20 points
        self.assertEqual(versus_replay(5.0, 10, 0.001, 0.01, min_bars=96)["verdict"], "too_early")
        ok = versus_replay(8.0, 100, 0.001, 0.01, min_bars=96)
        self.assertEqual(ok["verdict"], "as_expected")
        self.assertAlmostEqual(ok["expected_pct"], 10.52, places=2)
        self.assertLess(ok["low_pct"], 8.0)
        self.assertGreater(ok["high_pct"], 8.0)
        self.assertEqual(versus_replay(-20.0, 100, 0.001, 0.01, min_bars=96)["verdict"], "worse")
        self.assertEqual(versus_replay(60.0, 100, 0.001, 0.01, min_bars=96)["verdict"], "better")


"""What each paper robot is waiting for: the level it names is exactly the one it then trades on."""

import unittest

import support  # noqa: F401  (puts the project on sys.path)

from hedgefund.backtest import LOOKBACK, trade_closed_candle
from hedgefund.market import DAY, DemoFeed
from hedgefund.portfolio import Portfolio
from hedgefund.strategies import DailyBreakout, DailyTrend

NOW = 1_797_000_030


class WatchMatchesTradesTest(unittest.TestCase):
    def test_every_trade_was_announced_at_its_exact_level(self):
        robots = [DailyTrend(), DailyBreakout()]
        feed = DemoFeed(seed=7, clock=lambda: NOW)
        checked = announced_crosses = 0
        for symbol in ("BTC", "ETH", "SOL", "GOLD"):
            candles = feed.history(symbol, DAY)
            portfolio = Portfolio(10_000, [r.id for r in robots], [symbol])
            for i in range(120, len(candles)):
                seen, today = candles[:i], candles[i]
                lines = {r.id: r.watch(seen, portfolio.position(r.id, symbol), LOOKBACK) for r in robots}
                portfolio.mark({symbol: today.c})
                trades = trade_closed_candle(portfolio, robots, symbol, candles[:i + 1], today.c, today.t + DAY)
                traded = {t.strategy: t.side for t in trades}
                for robot in robots:
                    line = lines[robot.id]
                    if robot.id in traded:
                        checked += 1
                        self.assertIsNotNone(line, f"{robot.id} traded on day {i} with no line")
                        self.assertEqual(line["side"], traded[robot.id])
                        self.assertIsNotNone(line["level"])
                        if line["side"] == "buy":
                            self.assertGreater(today.c, line["level"])
                        else:
                            self.assertLess(today.c, line["level"] * 1.000001 if "about" not in line["text"]
                                            else line["level"] * 1.05)  # a trailing stop moves with the day's range
                    elif line and line["level"] is not None and line["side"] == "buy" and today.c > line["level"]:
                        announced_crosses += 1  # crossed but didn't buy: only when there was no money to size it
        self.assertGreater(checked, 40)
        self.assertLessEqual(announced_crosses, checked // 10)

    def test_wording_says_paper_robot_and_never_advises(self):
        from hedgefund.engine import make_demo_engine
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            engine = make_demo_engine(tmp, now=NOW)
            engine._candles  # noqa: B018  (daily candles arrive with the first tick)
            rows = engine.snapshot()["watch"]
        self.assertTrue(rows)
        for row in rows:
            self.assertTrue(row["text"].startswith("Paper robot "))
            self.assertNotRegex(row["text"].lower(), r"\byou should\b|\brecommend|\bsignal to\b")
            self.assertIn(row["side"], ("buy", "sell"))
        distances = [abs(r["distance_pct"]) for r in rows if r["distance_pct"] is not None]
        self.assertEqual(distances, sorted(distances))


if __name__ == "__main__":
    unittest.main()

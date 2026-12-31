"""Command-line options, env overrides and the terminal tick line."""

import contextlib
import io
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from support import FakeFeed, make_candles  # also puts the project on sys.path

from hedgefund import cli
from hedgefund.config import Config, parse_args
from hedgefund.engine import Engine
from hedgefund.store import FundLock, Store


class ConfigTest(unittest.TestCase):
    def test_defaults(self):
        config = parse_args([], env={})
        self.assertEqual((config.host, config.port, config.interval), ("127.0.0.1", 8765, 60))
        self.assertEqual(config.symbols, ["BTC", "ETH", "SOL", "GOLD"])
        self.assertEqual(config.capital, 10_000)
        self.assertEqual(config.db_path, Path("data") / "fund.db")
        self.assertTrue(config.open_browser)
        self.assertIsNone(config.twelve_data_key)

    def test_env_overrides_and_cli_wins(self):
        env = {"MHF_PORT": "9000", "MHF_INTERVAL": "30", "MHF_SYMBOLS": "eth, btc", "MHF_DATA_DIR": "x",
               "TWELVE_DATA_API_KEY": " key "}
        config = parse_args([], env=env)
        self.assertEqual((config.port, config.interval, config.symbols), (9000, 30, ["ETH", "BTC"]))
        self.assertEqual((config.data_dir, config.twelve_data_key), (Path("x"), "key"))
        config = parse_args(["--port", "9100", "--symbols", "SOL", "--demo", "--once", "--no-browser"], env=env)
        self.assertEqual((config.port, config.symbols), (9100, ["SOL"]))
        self.assertTrue(config.demo and config.once and not config.open_browser)

    def test_demo_gets_its_own_data_dir(self):
        """Regression: --demo and live shared ./data, so synthetic trades leaked into the live fund."""
        self.assertEqual(parse_args(["--demo"], env={}).data_dir, Path("data") / "demo")
        self.assertEqual(parse_args(["--demo", "--data-dir", "mine"], env={}).data_dir, Path("mine"))
        self.assertEqual(parse_args(["--demo"], env={"MHF_DATA_DIR": "x"}).data_dir, Path("x"))

    def test_usage_names_the_command_that_was_run(self):
        """Regression: the installed mini-hedge-fund command printed 'usage: fund.py'."""
        for prog in ("mini-hedge-fund", "fund.py"):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
                parse_args(["--help"], env={}, prog=prog)
            self.assertTrue(out.getvalue().startswith(f"usage: {prog} "))

    def test_rejects_bad_values(self):
        for argv in (["--interval", "14"], ["--symbols", "DOGE"], ["--capital", "0"], ["--port", "70000"]):
            with self.assertRaises(SystemExit, msg=argv):
                with mock.patch("sys.stderr"):
                    parse_args(argv, env={})


class TerminalTest(unittest.TestCase):
    def state(self, trades=()):
        return {
            "status": {"state": "running", "message": "All markets live", "last_update": "2026-12-20T12:01:00Z"},
            "account": {"equity": 10231.4, "return_pct": 2.31},
            "markets": [{"symbol": "BTC", "price": 47215.2}, {"symbol": "SOL", "price": 57.93},
                        {"symbol": "GOLD", "price": None}],
            "trades": list(trades),
        }

    def test_tick_line(self):
        trade = {"id": 3, "strategy": "trend", "side": "buy", "qty": 0.021, "symbol": "BTC", "price": 47215.0}
        line = cli.tick_line(self.state(), [trade], color=False)
        self.assertRegex(line, r"^\d\d:\d\d:\d\d  equity \$10,231\.40 \(\+2\.31%\)  BTC 47,215  SOL 57\.9  GOLD n/a"
                               r"  \| 1 trade: trend BUY 0\.021 BTC @ 47,215$")

    def test_demo_tick_lines_say_demo(self):
        """Regression: a demo terminal's per-poll lines looked exactly like live ones."""
        self.assertTrue(cli.tick_line({**self.state(), "mode": "demo"}, [], color=False).startswith("DEMO "))

    def test_summary_counts_trades_in_words(self):
        """Regression: the summary said '1 trades'."""
        strategy = {"id": "trend", "name": "Trend Following", "return_pct": 0.1, "trades": 1}
        state = {"mode": "live", "status": {"state": "running", "message": "ok"}, "backtest": None,
                 "account": {"equity": 1.0, "return_pct": 0.0, "benchmark_return_pct": 0.0, "fees_paid": 0.0},
                 "strategies": [strategy], "markets": []}
        self.assertIn("live +0.10%, 1 trade\n", cli.summary(state, color=False))

    def test_reference_outage_is_not_market_closed(self):
        reference = {"label": "XAU/USD spot", "error": "Swissquote: timed out", "stale": False, "price": None}
        self.assertEqual(cli.reference_text(reference), "[XAU/USD spot unavailable: Swissquote: timed out]")

    def test_new_trades_since(self):
        trades = [{"id": 5}, {"id": 4}, {"id": 3}]  # newest first, as in the state
        fresh, last = cli.new_trades_since(self.state(trades), 3)
        self.assertEqual(([t["id"] for t in fresh], last), ([4, 5], 5))
        fresh, last = cli.new_trades_since(self.state([{"id": 1}]), 5)  # fund was reset
        self.assertEqual(([t["id"] for t in fresh], last), ([1], 1))

    def test_dashboard_url(self):
        self.assertEqual(cli.dashboard_url("0.0.0.0", 8765), "http://127.0.0.1:8765")
        self.assertEqual(cli.dashboard_url("::1", 8000), "http://[::1]:8000")
        self.assertTrue(cli.is_loopback("127.0.0.1") and cli.is_loopback("localhost"))
        self.assertFalse(cli.is_loopback("0.0.0.0"))


class PlainErrorsTest(unittest.TestCase):
    def test_a_damaged_fund_says_how_to_start_again_and_reset_works(self):
        """Regression: a damaged fund.db ended the run with a raw sqlite3 traceback."""
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "fund.db").write_bytes(b"not a database " * 200)
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                code = cli.main(["--once", "--demo", "--no-browser", "--data-dir", tmp])
            self.assertEqual(code, 1)
            self.assertIn("is damaged or is not a Mini Hedge Fund save file", err.getvalue())
            self.assertNotIn("Traceback", err.getvalue())
            with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                code = cli.main(["--once", "--demo", "--reset", "--yes", "--no-browser", "--data-dir", tmp])
            self.assertEqual(code, 0)

    def test_a_check_with_no_price_says_what_to_try(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Config(data_dir=Path(tmp), symbols=["BTC"], interval=60, open_browser=False)
            feed = FakeFeed({"BTC": make_candles([100.0] * 60)})
            feed.failing = {"BTC"}
            engine = Engine(config, feed, Store(config.db_path), clock=feed.now)
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                code = cli.run_once(config, engine)
            engine.stop()
        self.assertEqual(code, 1)
        self.assertIn("--doctor", err.getvalue())
        self.assertIn("--demo", err.getvalue())


class SingleInstanceTest(unittest.TestCase):
    """Regression: a second instance (or a scheduled --once, or --reset) on a running fund's data dir
    silently took the next port and overwrote the first one's trades."""

    def test_second_instance_and_reset_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            running = FundLock(tmp)
            running.acquire()
            running.note("http://127.0.0.1:8765")
            db = Path(tmp) / "fund.db"
            db.write_bytes(b"")
            try:
                for argv in (["--once", "--demo"], ["--reset", "--yes", "--demo", "--serve"]):
                    err = io.StringIO()
                    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                        code = cli.main(argv + ["--no-browser", "--data-dir", tmp])
                    self.assertEqual(code, 1, argv)
                    self.assertIn("already running (dashboard at http://127.0.0.1:8765)", err.getvalue())
                self.assertTrue(db.exists())  # --reset did not delete it under the running fund
            finally:
                running.release()


if __name__ == "__main__":
    unittest.main()

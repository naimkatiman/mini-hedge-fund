"""--try: one rule tested against holding, answered and finished, with every try counted across runs."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import support  # noqa: F401  (puts the project on sys.path)

from hedgefund import cli
from hedgefund.config import Config, build_parser
from hedgefund.market import DemoFeed, FeedError
from hedgefund.trial import EXIT_BAD_INPUT, EXIT_NO_PRICES, TRIES_FILE, TryLog, run_try

NOW = 1_797_000_030


class DeadFeed:
    def history(self, symbol, seconds):
        raise FeedError("Kraken: can't connect; Coinbase: can't connect; Binance: can't connect")


class TryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(data_dir=Path(self.tmp.name), demo=True, open_browser=False)
        self.feed = DemoFeed(seed=42, clock=lambda: NOW)

    def tearDown(self):
        self.tmp.cleanup()

    def run_json(self, robot="trend1d", sets=(), feed=None):
        lines = []
        code = run_try(self.config, feed or self.feed, robot, list(sets), True, out=lines.append)
        return code, json.loads("\n".join(lines))

    def test_an_answer_with_the_yardstick_and_where_the_prices_came_from(self):
        code, answer = self.run_json(sets=["fast=10", "slow=30"])
        self.assertIn(code, (0, 3))
        self.assertEqual(answer["verdict"], "met_the_bar" if code == 0 else "did_not_meet_the_bar")
        self.assertEqual([row["period"] for row in answer["numbers"]], ["Whole replay", "First half", "Second half"])
        self.assertEqual(answer["rule"]["changed_from_usual"], {"fast": 10, "slow": 30})
        self.assertTrue(answer["prices"]["synthetic"])
        self.assertTrue(answer["paper_only"])
        self.assertEqual(answer["tries_on_these_prices"], 1)
        self.assertLess(len(json.dumps(answer)), 4096)

    def test_tries_add_up_across_separate_runs(self):
        """The most important rule: an agent looping through settings must not be told its luckiest one is real."""
        _, first = self.run_json(sets=["fast=10", "slow=30"])
        for fast in (5, 8, 12, 15):
            self.run_json(sets=[f"fast={fast}"])
        _, again = self.run_json(sets=["fast=10", "slow=30"])
        self.assertEqual(again["tries_on_these_prices"], 5)  # the same settings again are not a new try
        self.assertEqual(again["numbers"], first["numbers"])
        if first["luck_pct"] is not None:
            self.assertGreaterEqual(again["luck_pct"], first["luck_pct"])
        self.assertTrue((Path(self.tmp.name) / TRIES_FILE).exists())

    def test_the_dashboard_lab_and_try_share_one_count(self):
        from hedgefund.engine import make_demo_engine
        with tempfile.TemporaryDirectory() as tmp:
            engine = make_demo_engine(tmp, now=float(NOW))
            engine.lab("trend1d", {"fast": "10", "slow": "30"})
            config = Config(data_dir=Path(tmp), demo=True, open_browser=False)
            lines = []
            run_try(config, DemoFeed(seed=engine.config.seed, clock=lambda: NOW), "trend1d", ["fast=12"], True,
                    out=lines.append)
            self.assertEqual(json.loads("\n".join(lines))["tries_on_these_prices"], 2)

    def test_a_damaged_count_starts_again(self):
        (Path(self.tmp.name) / TRIES_FILE).write_text("{not json", encoding="utf-8")
        code, answer = self.run_json()
        self.assertEqual(answer["tries_on_these_prices"], 1)

    def test_bad_input_names_the_closest_valid_choice(self):
        code, answer = self.run_json(sets=["fats=10"])
        self.assertEqual(code, EXIT_BAD_INPUT)
        self.assertIn("Did you mean fast?", answer["error"])
        self.assertIn("--try trend1d --set", answer["fix"])
        code, answer = self.run_json(robot="trend")
        self.assertEqual(code, EXIT_BAD_INPUT)
        self.assertIn("Did you mean trend1d?", answer["error"])
        code, answer = self.run_json(sets=["fast"])
        self.assertEqual(code, EXIT_BAD_INPUT)
        self.assertIn("name=value", answer["error"])
        self.assertFalse((Path(self.tmp.name) / TRIES_FILE).exists())  # nothing was tried

    def test_a_dead_feed_fails_plainly_and_never_falls_back_to_made_up_prices(self):
        self.config.demo = False
        code, answer = self.run_json(feed=DeadFeed())
        self.assertEqual(code, EXIT_NO_PRICES)
        self.assertIn("Kraken", answer["error"])
        self.assertIn("--doctor", answer["fix"])
        self.assertNotIn("verdict", answer)

    def test_try_log_forgets_old_prices_first(self):
        log = TryLog(Path(self.tmp.name))
        result = {"robot": "trend1d", "settings": {"fast": 10}, "periods": [{"yours": {"return_pct": 1.0}}]}
        for day in range(60):
            log.count(dict(result), ["BTC"], day)
        groups = json.loads((Path(self.tmp.name) / TRIES_FILE).read_text())["groups"]
        self.assertEqual(len(groups), 40)
        self.assertIn(TryLog.group_key("trend1d", ["BTC"], 59), groups)


class CommandLineTest(unittest.TestCase):
    def test_try_from_the_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = cli.main(["--try", "breakout1d", "--set", "high_days=40", "--demo", "--data-dir", tmp, "--json"])
            self.assertIn(code, (0, 3))
            self.assertEqual(json.loads(out.getvalue())["rule"]["robot"], "breakout1d")
            self.assertFalse((Path(tmp) / "fund.db").exists())  # the paper fund is never touched

    def test_set_and_json_need_try(self):
        for argv in (["--set", "fast=10"], ["--json"]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                cli.main(argv)
            self.assertEqual(caught.exception.code, 2)

    def test_no_terminal_prints_how_to_try_instead_of_hanging(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(cli, "no_terminal", return_value=True):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                code = cli.main(["--demo", "--no-browser", "--data-dir", tmp])
        self.assertEqual(code, 2)
        self.assertIn("--try trend1d", err.getvalue())
        self.assertIn("--serve", err.getvalue())

    def test_no_option_takes_a_broker_or_exchange_key(self):
        """Paper only: no command-line option may accept an exchange, broker or wallet credential."""
        options = [opt for action in build_parser()._actions for opt in action.option_strings]
        for word in ("key", "secret", "token", "password", "broker", "wallet", "api"):
            self.assertFalse([opt for opt in options if word in opt.strip("-").split("-")], word)


if __name__ == "__main__":
    unittest.main()

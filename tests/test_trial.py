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

    def test_a_damaged_count_starts_again_and_says_so(self):
        (Path(self.tmp.name) / TRIES_FILE).write_text("{not json", encoding="utf-8")
        code, answer = self.run_json()
        self.assertEqual(answer["tries_on_these_prices"], 1)
        self.assertTrue(any("started again" in warning for warning in answer["warnings"]))
        self.assertTrue((Path(self.tmp.name) / (TRIES_FILE + ".bad")).exists())
        self.assertEqual(answer["tries_counted_in"], str((Path(self.tmp.name) / TRIES_FILE).resolve()))

    def test_a_new_day_or_fewer_markets_does_not_restart_the_count(self):
        """Regression: the count started at 1 after midnight UTC, and on any other set of markets."""
        for fast in (5, 8, 12):
            self.run_json(sets=[f"fast={fast}"])
        tomorrow = DemoFeed(seed=42, clock=lambda: NOW + 86_400)
        _, answer = self.run_json(sets=["fast=12"], feed=tomorrow)
        self.assertEqual(answer["tries_on_these_prices"], 3)
        self.config.symbols = ["BTC"]
        _, answer = self.run_json(sets=["fast=12"], feed=tomorrow)
        self.assertEqual(answer["tries_on_these_prices"], 4)
        far = DemoFeed(seed=42, clock=lambda: NOW + 200 * 86_400)
        with mock.patch("hedgefund.trial.time.time", return_value=NOW + 200 * 86_400):
            _, answer = self.run_json(sets=["fast=12"], feed=far)
        self.assertEqual(answer["tries_on_these_prices"], 1)  # tries on prices long gone stop counting

    def test_an_outage_counts_with_the_markets_asked_for(self):
        for fast in (5, 8):
            self.run_json(sets=[f"fast={fast}"])

        class SolDown:
            def history(inner, symbol, seconds):
                if symbol == "SOL":
                    raise FeedError("Kraken: can't connect")
                return self.feed.history(symbol, seconds)

        _, answer = self.run_json(sets=["fast=12"], feed=SolDown())
        self.assertEqual(answer["tries_on_these_prices"], 3)
        self.assertNotIn("SOL", answer["prices"]["markets"])
        self.assertTrue(any("SOL" in warning for warning in answer["warnings"]))

    def test_whole_number_settings_are_not_rounded(self):
        code, answer = self.run_json(sets=["fast=10.9"])
        self.assertEqual(code, EXIT_BAD_INPUT)
        self.assertIn("whole number", answer["error"])
        code, answer = self.run_json(sets=["fast=nan"])
        self.assertEqual(code, EXIT_BAD_INPUT)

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

    def test_junk_in_the_count_never_crashes_or_hangs(self):
        folder = Path(self.tmp.name)
        for junk in (b"\xff\xfe not utf-8", b'{"version":2,"robots":{"trend1d":{"a":{},"b":[Infinity,1],"c":[1]}}}',
                     b'{"version":2,"robots":[]}', b"[]"):
            (folder / TRIES_FILE).write_bytes(junk)
            code, answer = self.run_json(sets=["fast=12"])
            self.assertIn(code, (0, 3), junk)
        (folder / (TRIES_FILE + ".lock")).unlink()
        (folder / (TRIES_FILE + ".lock")).mkdir()  # a lock that can't be opened: go on without it
        code, answer = self.run_json(sets=["fast=13"])
        self.assertIn(code, (0, 3))

    def test_a_restart_is_reported_on_every_answer_while_it_matters(self):
        self.run_json(sets=["fast=5"])
        (Path(self.tmp.name) / TRIES_FILE).write_text("{not json", encoding="utf-8")
        for fast in (8, 12):
            _, answer = self.run_json(sets=[f"fast={fast}"])
            self.assertTrue(any("started again" in warning for warning in answer["warnings"]), fast)
        self.assertEqual(answer["tries_on_these_prices"], 2)

    def test_a_far_ahead_candle_does_not_wipe_the_count(self):
        for fast in (5, 8):
            self.run_json(sets=[f"fast={fast}"])
        ahead = DemoFeed(seed=42, clock=lambda: NOW + 400 * 86_400)
        with mock.patch("hedgefund.trial.time.time", return_value=NOW):
            self.run_json(sets=["fast=12"], feed=ahead)
            _, answer = self.run_json(sets=["fast=15"])
        self.assertEqual(answer["tries_on_these_prices"], 4)

    def test_minus_zero_is_the_same_try_as_zero(self):
        self.run_json(sets=["vol_target=0"])
        _, answer = self.run_json(sets=["vol_target=-0"])
        self.assertEqual(answer["tries_on_these_prices"], 1)

    def test_a_failed_save_keeps_the_count_and_says_so(self):
        for fast in (5, 8):
            self.run_json(sets=[f"fast={fast}"])
        with mock.patch.object(TryLog, "_save", side_effect=PermissionError("read-only folder")):
            _, answer = self.run_json(sets=["fast=12"])
        self.assertEqual(answer["tries_on_these_prices"], 3)
        self.assertTrue(any("could not be added" in warning for warning in answer["warnings"]))


class CommandLineTest(unittest.TestCase):
    def test_try_from_the_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = cli.main(["--try", "breakout1d", "--set", "high_days=40", "--demo", "--data-dir", tmp, "--json"])
            self.assertIn(code, (0, 3))
            self.assertEqual(json.loads(out.getvalue())["rule"]["robot"], "breakout1d")
            self.assertFalse((Path(tmp) / "fund.db").exists())  # the paper fund is never touched

    def test_long_replay_json(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["--long-replay", "--demo", "--json", "--symbols", "BTC"])
        answer = json.loads(out.getvalue())
        self.assertEqual(code, 0)
        self.assertTrue(answer["prices"]["synthetic"])
        self.assertTrue(answer["periods"] and all("holding_return_pct" in p for p in answer["periods"]))

    def test_set_and_json_need_a_command_that_answers_once(self):
        for argv in (["--set", "fast=10"], ["--json"], ["--once", "--json"]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                cli.main(argv)
            self.assertEqual(caught.exception.code, 2)

    def test_a_bad_option_with_json_answers_in_json_and_names_the_closest(self):
        for argv, expected in ((["--try", "trend1d", "--sett", "fast=10", "--json"], "did you mean --set?"),
                               (["--try", "trend1d", "--symbols", "DOGE", "--json"], "DOGE")):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as caught:
                cli.main(argv)
            self.assertEqual(caught.exception.code, 2)
            self.assertIn(expected, json.loads(out.getvalue())["error"])
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            cli.main(["--onse"])
        self.assertIn("did you mean --once?", err.getvalue())

    def test_a_start_with_no_terminal_says_how_to_try_and_still_serves(self):
        """Regression: refusing to start with no terminal broke nohup, services and the site's daily start
        check. It now says how to get one answer that ends, then starts the dashboard as asked."""
        import socket
        import subprocess
        import sys
        import time
        import urllib.request
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as tmp:
            child = subprocess.Popen([sys.executable, str(root / "fund.py"), "--demo", "--no-browser", "--port", str(port),
                                      "--data-dir", tmp], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE, text=True)
            try:
                answer, deadline = None, time.monotonic() + 60
                while answer is None and time.monotonic() < deadline and child.poll() is None:
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=2) as response:
                            answer = response.status
                    except OSError:
                        time.sleep(0.3)
                self.assertEqual(answer, 200)
            finally:
                child.terminate()
                try:
                    _, err = child.communicate(timeout=20)
                except subprocess.TimeoutExpired:
                    child.kill()
                    _, err = child.communicate()
        self.assertIn("--try trend1d", err)

    def test_no_option_takes_a_broker_or_exchange_key(self):
        """Paper only: no command-line option may accept an exchange, broker or wallet credential."""
        options = [opt for action in build_parser()._actions for opt in action.option_strings]
        for word in ("key", "secret", "token", "password", "broker", "wallet", "api"):
            self.assertFalse([opt for opt in options if word in opt.strip("-").split("-")], word)


if __name__ == "__main__":
    unittest.main()

"""--doctor: plain answers about what a first run needs, without changing anything."""

import tempfile
import time
import unittest
from pathlib import Path

from support import load_fixture

from hedgefund.config import Config
from hedgefund.doctor import run_doctor
from hedgefund.market import FeedError


def fake_fetch(down=(), clock_offset=0.0):
    def fetch(url):
        for name in down:
            if name in url:
                raise FeedError("can't connect")
        if "Time" in url:
            return {"error": [], "result": {"unixtime": int(time.time() - clock_offset)}}
        if "/api/v3/time" in url:
            return {"serverTime": int((time.time() - clock_offset) * 1000)}
        if "kraken" in url:
            return load_fixture("kraken_ticker.json")
        if "coinbase" in url:
            return load_fixture("coinbase_candles_btc.json")
        if "binance" in url:
            return load_fixture("binance_klines_btc.json")
        if "swissquote" in url:
            return load_fixture("swissquote_xauusd.json")
        raise AssertionError(url)
    return fetch


class DoctorTest(unittest.TestCase):
    def run_it(self, saved=None, **fetch_args):
        lines = []
        with tempfile.TemporaryDirectory() as tmp:
            config = Config(data_dir=Path(tmp) / "data", port=0, open_browser=False)
            if saved is not None:
                config.data_dir.mkdir(parents=True)
                (config.data_dir / "fund.db").write_bytes(saved)
            code = run_doctor(config, fetch=fake_fetch(**fetch_args), out=lines.append)
            created = list((Path(tmp) / "data").iterdir())
        return code, "\n".join(lines), created

    def test_a_damaged_saved_fund_is_a_problem_with_a_fix(self):
        code, text, created = self.run_it(saved=b"not a database " * 200)
        self.assertEqual(code, 1)
        self.assertIn("the saved fund can't be read", text)
        self.assertIn("--reset", text)
        self.assertNotIn("fund.db-wal", [p.name for p in created])  # read-only: the check-up wrote nothing to the fund

    def test_json_answer_for_programs(self):
        import json
        lines = []
        with tempfile.TemporaryDirectory() as tmp:
            config = Config(data_dir=Path(tmp) / "data", port=0, open_browser=False)
            code = run_doctor(config, fetch=fake_fetch(down=("kraken", "coinbase", "binance", "swissquote")),
                              out=lines.append, as_json=True)
        answer = json.loads("\n".join(lines))
        self.assertEqual((code, answer["verdict"]), (1, "needs_fixing"))
        failed = [check for check in answer["checks"] if check["status"] == "fail"]
        self.assertTrue(failed and all(check["fix"] for check in failed))

    def test_all_good(self):
        code, text, created = self.run_it()
        self.assertEqual(code, 0)
        self.assertIn("ok    Kraken", text)
        self.assertIn("ok    Binance", text)
        self.assertIn("Everything is ready", text)
        self.assertEqual([p.name for p in created], ["fund.lock"])  # no fund is created

    def test_kraken_blocked_is_fine_when_a_backup_answers(self):
        code, text, _ = self.run_it(down=("kraken", "coinbase"))
        self.assertEqual(code, 0)
        self.assertIn("note  Kraken             not reachable", text)
        self.assertIn("every market has a working source", text)

    def test_nothing_reachable_says_what_to_do(self):
        code, text, _ = self.run_it(down=("kraken", "coinbase", "binance", "swissquote"))
        self.assertEqual(code, 1)
        self.assertIn("no source answered for BTC, ETH, SOL, GOLD", text)
        self.assertIn("python fund.py --demo", text)

    def test_a_wrong_clock_is_a_problem(self):
        code, text, _ = self.run_it(clock_offset=-120)  # the servers are 2 minutes ahead
        self.assertEqual(code, 1)
        self.assertIn("behind Kraken's clock", text)
        self.assertIn("automatic date and time", text)


if __name__ == "__main__":
    unittest.main()

"""The day-by-day record: one fingerprinted line per day, and --verify names the first day that was changed."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import support  # noqa: F401  (puts the project on sys.path)

from hedgefund import ledger
from hedgefund.cli import main

DAY = 86_400
START = 1_797_000_000 - 1_797_000_000 % DAY  # midnight UTC


def trade(n, t):
    return {"id": n, "time": ledger.datetime.fromtimestamp(t, ledger.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "strategy": "trend1d", "symbol": "BTC", "side": "buy" if n % 2 else "sell", "qty": 0.01,
            "price": 90_000.0 + n, "fee": 2.34, "notional": 900.0, "realized_pnl": None if n % 2 else 12.5,
            "reason": "test"}


def build(path, days=5):
    """Runs every 6 hours for ``days`` days, one trade a day at noon."""
    trades = []
    for d in range(days):
        for hour in (1, 7, 13, 19):
            now = START + d * DAY + hour * 3600
            if hour == 13:
                trades.append(trade(d + 1, START + d * DAY + 12 * 3600))
            ledger.update(path, {"account": {"equity": 10_000 + d, "return_pct": d / 100}}, list(trades), now)
    return trades


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue() + err.getvalue()


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.path = self.dir / "ledger.jsonl"
        self.trades = build(self.path)
        self.entries = ledger.read(self.path)

    def edit(self, number, change):
        lines = self.path.read_text().splitlines()
        entry = json.loads(lines[number])
        change(entry)
        lines[number] = json.dumps(entry, sort_keys=True, separators=(",", ":"))
        self.path.write_text("\n".join(lines) + "\n")

    def test_one_line_per_day_each_trade_once(self):
        self.assertEqual([e["day"] for e in self.entries], sorted({e["day"] for e in self.entries}))
        self.assertEqual(len(self.entries), 5)
        self.assertEqual([t["id"] for e in self.entries for t in e["trades"]], [1, 2, 3, 4, 5])
        self.assertEqual(ledger.check(self.entries, self.trades), [])

    def test_earlier_days_are_never_rewritten(self):
        before = self.path.read_text().splitlines()[:4]
        ledger.update(self.path, {"account": {"equity": 1}}, self.trades, START + 4 * DAY + 23 * 3600)
        self.assertEqual(self.path.read_text().splitlines()[:4], before)

    def test_changing_one_old_trade_names_the_day(self):
        self.edit(1, lambda e: e["trades"][0].update(price=1.0))
        problems = ledger.check(ledger.read(self.path))
        self.assertEqual(problems, [f"{self.entries[1]['day']}: its contents were changed after it was written"])
        code, text = run("--verify", str(self.path))
        self.assertEqual(code, 1)
        self.assertIn(self.entries[1]["day"], text)

    def test_rebuilding_one_fingerprint_breaks_the_next_day(self):
        def forge(entry):
            entry["trades"][0]["price"] = 1.0
            entry["hash"] = ledger.fingerprint(entry)
        self.edit(1, forge)
        self.assertEqual(ledger.check(ledger.read(self.path)),
                         [f"{self.entries[2]['day']}: does not follow the day before it "
                          "(a line was changed, added or removed)"])

    def test_removing_a_day_is_caught(self):
        lines = self.path.read_text().splitlines()
        self.path.write_text("\n".join(lines[:2] + lines[3:]) + "\n")
        self.assertIn(self.entries[3]["day"], ledger.check(ledger.read(self.path))[0])

    def test_fund_that_no_longer_matches(self):
        changed = [dict(t) for t in self.trades]
        changed[2]["realized_pnl"] = 999.0
        self.assertEqual(ledger.check(self.entries, changed),
                         [f"{self.entries[2]['day']}: trade 3 in the fund no longer matches the record"])
        self.assertIn("no longer in the fund", ledger.check(self.entries, self.trades[:-1])[0])

    def test_trades_from_before_the_record_go_in_its_first_line(self):
        path = self.dir / "late.jsonl"
        ledger.update(path, {"account": {"equity": 1}}, self.trades, START + 9 * DAY)
        (first,) = ledger.read(path)
        self.assertEqual(len(first["trades"]), 5)

    def test_verify_ok_and_missing(self):
        code, text = run("--verify", str(self.path))
        self.assertEqual(code, 0, text)
        self.assertIn("OK: 5 days", text)
        code, text = run("--verify", str(self.dir / "nothing.jsonl"))
        self.assertEqual(code, 1)
        self.assertIn("No day-by-day record", text)

    def test_export_writes_the_record_and_verify_checks_the_fund(self):
        data, site = self.dir / "fund", self.dir / "site"
        code, text = run("--demo", "--export", str(site), "--data-dir", str(data), "--no-browser")
        self.assertEqual(code, 0, text)
        self.assertTrue((site / "ledger.jsonl").exists())
        code, text = run("--verify", "--data-dir", str(data))
        self.assertEqual(code, 0, text)
        self.assertIn("matches the fund's trades", text)


if __name__ == "__main__":
    unittest.main()

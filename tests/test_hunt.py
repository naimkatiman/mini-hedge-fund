"""The strategy hunter: separate roles, the 1.5 bar on held-back prices, a log that survives restarts."""

import io
import json
import math
import random
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import support  # noqa: F401  (puts the project on sys.path)

from hedgefund import hunt
from hedgefund.cli import main
from hedgefund.market import DAY, Candle

FEE, SLIP = 0.0026, 0.0005
NOW = hunt.CUT + 4 * 365 * DAY


def walk(seed, days, drift=0.0, vol=0.035, start=hunt.DATA_START):
    rng, price, out = random.Random(seed), 100.0, []
    for i in range(days):
        before = price
        price *= math.exp(rng.gauss(drift - 0.5 * vol * vol, vol))
        out.append(Candle(start + i * DAY, before, max(before, price) * 1.01, min(before, price) * 0.99, price, 1.0))
    return out


def market(drift=0.0, extra_days=0, seed=0):
    days = (NOW - hunt.DATA_START) // DAY + extra_days
    return {s: walk(seed + i, days, drift) for i, s in enumerate(hunt.PAIRS)}


def quiet(*_):
    pass


class RulesTest(unittest.TestCase):
    def test_validate(self):
        good = hunt.validate({"entry": "trend", "fast": 10, "slow": 40})
        self.assertEqual(good["atr_stop"], 0.0)
        for bad in ({"entry": "magic"}, {"entry": "trend", "fast": 40, "slow": 10},
                    {"entry": "breakout", "days": 999, "exit_days": 10}, {"entry": "dip", "window": 20, "z": "x"},
                    {"entry": "trend", "fast": 10, "slow": 40, "trend_sma": 2}):
            with self.assertRaises(hunt.HuntError):
                hunt.validate(bad)
        self.assertEqual(hunt.fingerprint(good), hunt.fingerprint(dict(reversed(list(good.items())))))

    def test_random_rules_are_valid_and_described(self):
        rng = random.Random(1)
        for _ in range(300):
            spec = hunt.random_spec(rng)
            self.assertEqual(hunt.validate(spec), spec)
            self.assertLessEqual(hunt.Rule(spec).warmup, hunt.MAX_WINDOW + 2)
            self.assertTrue(hunt.describe(spec).endswith("."))
            self.assertEqual(hunt.validate(hunt.mutate(spec, rng))["entry"], spec["entry"])


class HuntTest(unittest.TestCase):
    def run_hunt(self, folder, prices, budget, clock=NOW):
        return hunt.run_hunt(folder, FEE, SLIP, budget=budget, out=quiet, prices=lambda: prices, clock=lambda: clock)

    def test_no_edge_no_survivors(self):
        summary = self.run_hunt(tempfile.mkdtemp(), market(), 30)
        self.assertEqual((summary["tried"], summary["survived"]), (30, 0))
        self.assertEqual(sum(summary["kill_reasons"].values()), 30)

    def test_a_planted_edge_is_found(self):
        sys_path = str(Path(__file__).resolve().parents[1] / "scripts")
        import sys
        sys.path.insert(0, sys_path)
        import hunt_selftest
        summary = self.run_hunt(tempfile.mkdtemp(), hunt_selftest.prices(11, 0.004), 60, clock=hunt_selftest.NOW)
        self.assertGreater(summary["survived"], 0)

    def test_the_proposer_never_sees_held_back_results(self):
        """Same search prices, different held-back prices: the same ideas, in the same order."""
        first, second = market(drift=0.002), market(drift=0.002)
        other = market(drift=-0.002, seed=50)
        for symbol in second:  # replace everything from 2023 on
            second[symbol] = [c for c in second[symbol] if c.t < hunt.CUT] + [c for c in other[symbol] if c.t >= hunt.CUT]
        logs = []
        for prices in (first, second):
            folder = tempfile.mkdtemp()
            self.run_hunt(folder, prices, 25)
            logs.append([json.loads(line) for line in (Path(folder) / "hunt" / "ideas.jsonl").read_text().splitlines()])
        self.assertEqual([e["id"] for e in logs[0]], [e["id"] for e in logs[1]])
        self.assertTrue(any("held_back" in e for e in logs[0]))
        self.assertNotEqual([e.get("held_back") for e in logs[0]], [e.get("held_back") for e in logs[1]])

    def test_tester_and_judge_only_hold_their_own_prices(self):
        h = hunt.Hunt(tempfile.mkdtemp(), FEE, SLIP, prices=lambda: market(), clock=lambda: NOW)
        h.refresh_prices()
        self.assertLess(max(c.t for rows in h.tester.candles.values() for c in rows), hunt.CUT)
        self.assertLess(max(c.t for rows in h.judge.candles.values() for c in rows), h.state["held_back_end"])

    def test_restart_carries_on(self):
        folder, prices = tempfile.mkdtemp(), market()
        self.run_hunt(folder, prices, 4)
        summary = self.run_hunt(folder, prices, 4, clock=NOW + 3 * DAY)
        log = [json.loads(line) for line in (Path(folder) / "hunt" / "ideas.jsonl").read_text().splitlines()]
        self.assertEqual([e["n"] for e in log], list(range(1, 9)))
        self.assertEqual(len({e["id"] for e in log}), 8)
        self.assertEqual(summary["held_back_prices"].split(" to ")[1], hunt.iso_day(hunt.day_start(NOW) - DAY))

    def test_inbox(self):
        folder = Path(tempfile.mkdtemp())
        inbox = folder / "hunt" / "inbox"
        inbox.mkdir(parents=True)
        (inbox / "a-bad.json").write_text('{"entry": "trend", "fast": 50, "slow": 10}')
        (inbox / "b-good.json").write_text('{"entry": "breakout", "days": 30, "exit_days": 10}')
        self.run_hunt(folder, market(), 1)
        (entry,) = [json.loads(line) for line in (folder / "hunt" / "ideas.jsonl").read_text().splitlines()]
        self.assertEqual(entry["source"], "inbox: b-good.json")
        self.assertIn("fast must be shorter", (inbox / "done" / "a-bad.why.txt").read_text())

    def test_bar_and_luck_are_charged_for_every_look(self):
        with mock.patch.multiple(hunt, SEARCH_BAR=-99, MIN_TRADES=0), \
                mock.patch.object(hunt.Skeptic, "attack", return_value=({}, None)):
            folder = tempfile.mkdtemp()
            self.run_hunt(folder, market(), 6)
            log = [json.loads(line) for line in (Path(folder) / "hunt" / "ideas.jsonl").read_text().splitlines()]
        judged = [e for e in log if "held_back" in e]
        self.assertEqual([e["held_back"]["looks"] for e in judged], list(range(1, len(judged) + 1)))
        for e in judged:
            self.assertGreaterEqual(e["held_back"]["luck_after_looks_pct"], e["held_back"]["luck_pct"] - 1e-9)
            self.assertEqual(e["verdict"], "survived" if e["held_back"]["sharpe"] >= 1.5
                             and e["held_back"]["luck_after_looks_pct"] < 5 else "killed")

    def test_survivor_paper_trades_then_waits_for_approval(self):
        relaxed = mock.patch.multiple(hunt, BAR=-99, SEARCH_BAR=-99, MIN_TRADES=0, LUCK_BAR=2, PAPER_LUCK=2)
        prices = market(drift=0.003, extra_days=120)
        folder = tempfile.mkdtemp()
        with relaxed, mock.patch.object(hunt.Skeptic, "attack", return_value=({}, None)):
            summary = self.run_hunt(folder, prices, 1)
            (survivor,) = summary["survivors"]
            self.assertEqual(survivor["status"], "paper")
            early = hunt.Hunt(folder, FEE, SLIP, prices=lambda: prices, clock=lambda: NOW)
            with self.assertRaisesRegex(hunt.HuntError, "not ready"):
                early.approve(survivor["id"][:6])
            later = hunt.Hunt(folder, FEE, SLIP, prices=lambda: prices, clock=lambda: NOW + 110 * DAY)
            later.refresh_prices()
            (ready,) = later.survivors()
            self.assertGreaterEqual(ready["paper"]["days"], hunt.PAPER_DAYS)
            self.assertEqual(ready["status"], "ready", ready["paper"])
            entry = later.approve(survivor["id"][:6])
            self.assertIn("no real orders", entry["note"])
            self.assertEqual(later.survivors()[0]["status"], "approved")
            with self.assertRaisesRegex(hunt.HuntError, "already approved"):
                later.approve(survivor["id"])

    def test_sharpe(self):
        self.assertEqual(hunt.sharpe([100, 100, 100]), 0.0)
        self.assertGreater(hunt.sharpe([100 * 1.001 ** i * (1 + 0.01 * (-1) ** i) for i in range(400)]), 1)


class FamilyTest(unittest.TestCase):
    def test_families(self):
        a = hunt.validate({"entry": "breakout", "days": 22, "exit_days": 6})
        self.assertEqual(hunt.family(a), hunt.family(dict(a, days=24, atr_stop=6.3)))
        self.assertNotEqual(hunt.family(a), hunt.family(dict(a, days=60)))
        self.assertNotEqual(hunt.family(a), hunt.family(hunt.validate({"entry": "trend", "fast": 22, "slow": 60})))

    def test_one_look_per_family(self):
        folder = Path(tempfile.mkdtemp())
        inbox = folder / "hunt" / "inbox"
        inbox.mkdir(parents=True)
        (inbox / "a.json").write_text('{"entry": "breakout", "days": 22, "exit_days": 6}')
        (inbox / "b.json").write_text('{"entry": "breakout", "days": 24, "exit_days": 6, "atr_stop": 5}')
        with mock.patch.multiple(hunt, SEARCH_BAR=-99, MIN_TRADES=0), mock.patch.object(hunt.Tester, "test", return_value=({"sharpe": 1.2}, None)), \
                mock.patch.object(hunt.Skeptic, "attack", return_value=({}, None)):
            hunt.run_hunt(folder, FEE, SLIP, budget=2, out=quiet, prices=lambda: market(drift=0.003), clock=lambda: NOW)
        first, second = [json.loads(line) for line in (folder / "hunt" / "ideas.jsonl").read_text().splitlines()]
        self.assertIn("held_back", first)
        self.assertNotIn("held_back", second)
        self.assertTrue(second["why"].startswith("near-copy: #1"))


class SkepticTest(unittest.TestCase):
    def setUp(self):
        self.skeptic = hunt.Skeptic(hunt.Tester(market(), FEE, SLIP))
        self.spec = hunt.validate({"entry": "breakout", "days": 30, "exit_days": 10})

    def test_neighbours(self):
        near = self.skeptic.neighbours(self.spec)
        self.assertEqual(sorted((n["days"], n["exit_days"]) for n in near), [(24, 10), (30, 8), (30, 12), (36, 10)])

    def attack(self, scores):
        def score(spec, candles=None, fee=None, slippage=None):
            if fee:
                return scores["double"]
            if candles is not None:
                return scores["drop"].get(next(s for s in hunt.PAIRS if s not in candles), 1.5)
            return scores["near"].get((spec["days"], spec["exit_days"]), 1.5)
        with mock.patch.object(self.skeptic, "score", side_effect=score):
            return self.skeptic.attack(self.spec, 1.6)[1]

    def test_each_attack(self):
        self.assertIsNone(self.attack({"double": 1.2, "drop": {}, "near": {}}))
        self.assertIn("double", self.attack({"double": 0.3, "drop": {}, "near": {}}))
        self.assertIn("without SOL", self.attack({"double": 1.2, "drop": {"SOL": -0.1}, "near": {}}))
        self.assertIn("fitted", self.attack({"double": 1.2, "drop": {}, "near": {(24, 10): 0.2, (36, 10): -0.5}}))


class CliTest(unittest.TestCase):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = main(list(argv))
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue() + err.getvalue()

    def test_budget_needs_hunt(self):
        code, text = self.run_cli("--budget", "3")
        self.assertEqual(code, 2)
        self.assertIn("--budget only works with --hunt", text)

    def test_approve_unknown(self):
        folder = tempfile.mkdtemp()
        with mock.patch.object(hunt, "load_prices", return_value=market()):
            code, text = self.run_cli("--approve", "abc", "--data-dir", folder)
        self.assertEqual(code, 1)
        self.assertIn("Not approved: no survivor called abc", text)

    def test_hunt_command(self):
        folder = tempfile.mkdtemp()
        with mock.patch.object(hunt, "load_prices", return_value=market()):
            code, text = self.run_cli("--hunt", "--budget", "2", "--data-dir", folder)
        self.assertEqual(code, 0, text)
        self.assertIn("Tried 2, killed 2, survived 0", text)
        self.assertEqual(hunt.read_summary(Path(folder))["tried"], 2)


if __name__ == "__main__":
    unittest.main()


class RiskWallTest(unittest.TestCase):
    class FakePortfolio:
        def __init__(self, equity, slot):
            self.e, self.slot = equity, slot

        def equity(self, _):
            return self.e

        def slot_value(self, *_):
            return self.slot

    def window(self, gap_days=1, rng=2.0):
        t0 = hunt.CUT
        rows = [Candle(t0 + i * DAY, 100, 100 + rng / 2, 100 - rng / 2, 100, 1) for i in range(30)]
        return rows[:-1] + [Candle(rows[-2].t + gap_days * DAY, 100, 100 + rng / 2, 100 - rng / 2, 100, 1)]

    def rule(self, **extra):
        return hunt.Rule(hunt.validate({"entry": "breakout", "days": 20, "exit_days": 10, **extra}))

    def test_cap_on_one_trade(self):
        rule = self.rule()
        # a 3-range stop is 6% away; a full $2,500 slot would risk $150, 1.5% of $10,000: under the cap
        self.assertAlmostEqual(rule.risk_limit(self.FakePortfolio(10_000, 2_500), "BTC", self.window(), 1.0), 1.0)
        # wild market: ranges of 10, so the stop is 30% away; the cap allows 2% / 30% of the money
        size = rule.risk_limit(self.FakePortfolio(10_000, 2_500), "BTC", self.window(rng=10.0), 1.0)
        self.assertAlmostEqual(size * 2_500 * 0.30, 200, places=6)

    def test_brake_after_a_fall(self):
        rule, window = self.rule(), self.window()
        rule.observe(self.FakePortfolio(10_000, 2_500))
        self.assertAlmostEqual(rule.risk_limit(self.FakePortfolio(8_000, 2_000), "BTC", window, 1.0), 0.625)
        self.assertAlmostEqual(rule.risk_limit(self.FakePortfolio(6_000, 1_500), "BTC", window, 1.0), 0.25)

    def test_no_new_position_after_missing_prices(self):
        self.assertEqual(self.rule().risk_limit(self.FakePortfolio(10_000, 2_500), "BTC", self.window(gap_days=4), 1.0), 0.0)


class TooFastTest(unittest.TestCase):
    def test_flag_withholds_ready(self):
        folder = Path(tempfile.mkdtemp())
        h = hunt.Hunt(folder, FEE, SLIP, prices=lambda: market(), clock=lambda: NOW)
        h.ideas = [{"n": 7, "id": "abc123abc123", "verdict": "survived", "rule": "r", "spec": {"entry": "x"},
                    "held_back": {"sharpe": 1.6, "looks": 3}, "paper_since": hunt.day_start(NOW)}]
        h.candles = {"BTC": []}
        fast = {"days": 120, "return_pct": 80.0, "sharpe": 4.2, "trades": 9, "luck_pct": 0.5}
        with mock.patch.object(hunt, "paper", return_value=fast):
            (row,) = h.survivors()
        self.assertEqual(row["status"], "too fast")
        with mock.patch.object(hunt, "paper", return_value=dict(fast, sharpe=2.0)):
            self.assertEqual(h.survivors()[0]["status"], "ready")


class PaperGateTest(unittest.TestCase):
    def test_worthless_rules_are_rarely_ready(self):
        """200 paper records with no edge at all, looked at now and then until the day before they are dropped."""
        rng, ready = random.Random(5), 0
        h = hunt.Hunt(Path(tempfile.mkdtemp()), FEE, SLIP, prices=lambda: market(), clock=lambda: NOW)
        h.ideas = [{"n": 7, "id": "abc123abc123", "verdict": "survived", "rule": "r", "spec": {"entry": "x"},
                    "held_back": {"sharpe": 1.6, "looks": 3}, "paper_since": hunt.day_start(NOW)}]
        h.candles = {"BTC": []}
        for _ in range(200):
            curve = [hunt.CAPITAL]
            for _ in range(729):
                curve.append(curve[-1] * (1 + rng.gauss(0, 0.02)))
            for days in (90, 120, 150, 179, 270, 365, 450, 540, 635, 729):
                part = curve[:days + 1]
                with mock.patch.object(hunt, "replay", return_value={
                        "days": days, "curve": part[1:], "return_pct": (part[-1] / part[0] - 1) * 100,
                        "sharpe": round(hunt.sharpe(part), 2), "trades": 9}), \
                        mock.patch.object(hunt, "luck", return_value=0):  # the normal figure alone keeps this quick
                    h.candles = {"BTC": [mock.Mock(t=hunt.day_start(NOW) + d * DAY) for d in range(days)]}
                    h.clock = lambda days=days: NOW + days * DAY
                    if h.survivors()[0]["status"] == "ready":
                        ready += 1
                        break
        self.assertLessEqual(ready, 10, f"{ready} of 200 worthless rules were called ready")


class WeeklyReviewTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.prices = market(drift=0.003, extra_days=30)
        self.patches = [mock.patch.multiple(hunt, BAR=-99, SEARCH_BAR=-99, MIN_TRADES=0, LUCK_BAR=2),
                        mock.patch.object(hunt.Skeptic, "attack", return_value=({}, None))]
        for patch in self.patches:
            patch.start()
        hunt.run_hunt(self.folder, FEE, SLIP, budget=1, out=quiet, prices=lambda: self.prices, clock=lambda: NOW)

    def tearDown(self):
        for patch in self.patches:
            patch.stop()

    def later(self, days):
        return hunt.Hunt(self.folder, FEE, SLIP, prices=lambda: self.prices, clock=lambda: NOW + days * DAY)

    def test_not_due_in_the_first_week(self):
        self.assertFalse(self.later(3).review_due())
        self.assertTrue(self.later(8).review_due())

    def test_a_challenger_changes_one_setting_and_counts_as_a_try(self):
        h = self.later(8)
        champion = h.ideas[0]
        entry = h.review()
        self.assertEqual(entry["n"], 2)
        self.assertTrue(entry["source"].startswith("weekly review: " + champion["id"][:6]))
        changed = [k for k in champion["spec"] if champion["spec"][k] != entry["spec"][k]]
        self.assertEqual(len(changed), 1)
        self.assertEqual(entry.get("held_back", {}).get("looks"), 2)
        self.assertFalse(h.review_due())

    def test_a_winner_replaces_the_champion_and_starts_paper_from_zero(self):
        h = self.later(8)
        h.refresh_prices()
        better = lambda *_a, **_k: ({"sharpe": 9.0, "trades": 50}, None)  # noqa: E731
        with mock.patch.object(h.tester, "test", side_effect=better), \
                mock.patch.object(h.judge, "judge", side_effect=lambda spec, looks: (
                    {"sharpe": 9.0, "luck_pct": 0.0, "luck_after_looks_pct": 0.0, "looks": looks}, None)):
            entry = h.review()
        self.assertEqual(entry["verdict"], "survived")
        self.assertEqual(entry["replaces"], h.ideas[0]["id"])
        self.assertEqual(entry["paper_since"], hunt.day_start(NOW + 8 * DAY))
        statuses = {s["id"]: s["status"] for s in h.survivors()}
        self.assertEqual(statuses[h.ideas[0]["id"]], "replaced")
        self.assertEqual(statuses[entry["id"]], "paper")

    def test_a_loser_is_killed(self):
        h = self.later(8)
        h.refresh_prices()
        with mock.patch.object(h.tester, "test", return_value=({"sharpe": -5.0, "trades": 50}, None)):
            entry = h.review()
        self.assertEqual(entry["verdict"], "killed")
        self.assertIn("did not beat", entry["why"])
        self.assertEqual({s["status"] for s in h.survivors()}, {"paper"})

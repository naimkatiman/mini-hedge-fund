"""The strategy lab: your settings beside the usual ones, on the same days, cut in half too."""

import unittest

import support  # noqa: F401  (puts the project on sys.path)

from hedgefund.lab import LabError, parse_settings, run_lab, settings_form, verdict
from hedgefund.market import DAY, DemoFeed

NOW = 1_797_000_030


def demo_candles():
    feed = DemoFeed(seed=42, clock=lambda: NOW)
    return {s: feed.history(s, DAY) for s in ("BTC", "ETH", "SOL", "GOLD")}


class SettingsTest(unittest.TestCase):
    def test_form_has_bounds_and_defaults(self):
        form = settings_form()
        fast = next(f for f in form["trend1d"] if f["key"] == "fast")
        self.assertEqual((fast["default"], fast["min"], fast["max"], fast["step"]), (20, 2, 100, 1))

    def test_good_and_bad_settings(self):
        self.assertEqual(parse_settings("trend1d", {"fast": "10", "slow": "30"}), {"fast": 10, "slow": 30})
        self.assertEqual(parse_settings("breakout1d", {"vol_target": "0"}), {"vol_target": 0.0})
        for robot, raw, message in [("trend1d", {"fast": "60"}, "shorter than the slow one"),
                                    ("trend1d", {"fast": "abc"}, "not a number"),
                                    ("trend1d", {"slow": "5000"}, "from 5 to 300"),
                                    ("trend1d", {"atr_period": "3"}, "no setting called"),
                                    ("meanrev", {}, "daily robots")]:
            with self.assertRaisesRegex(LabError, message):
                parse_settings(robot, raw)


class RunLabTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.candles = demo_candles()

    def test_same_days_for_both_and_two_halves(self):
        result = run_lab(self.candles, "trend1d", {"fast": 10, "slow": 30}, 10_000, 0.0026, 0.0005)
        whole, first, second = result["periods"]
        self.assertEqual(first["bars"] + second["bars"], whole["bars"])
        self.assertEqual((first["from"], second["to"]), (whole["from"], whole["to"]))
        self.assertEqual(first["to"], second["from"])
        self.assertEqual(result["settings"]["fast"], 10)
        self.assertEqual(result["usual_settings"]["fast"], 20)
        self.assertIn("Only the live paper fund", result["warning"])

    def test_usual_settings_match_themselves(self):
        result = run_lab(self.candles, "breakout1d", {}, 10_000, 0.0026, 0.0005)
        for period in result["periods"]:
            self.assertEqual(period["yours"], period["usual"])
        self.assertIn("did the same as the usual ones", result["verdict"])

    def test_no_candles(self):
        with self.assertRaisesRegex(LabError, "no daily candles"):
            run_lab({"BTC": []}, "trend1d", {}, 10_000, 0.0026, 0.0005)


class VerdictTest(unittest.TestCase):
    def period(self, yours, usual, hold=1.0, span="1.5 years"):
        return {"span": span, "hold_return_pct": hold, "yours": {"return_pct": yours}, "usual": {"return_pct": usual}}

    def test_wins_both_halves(self):
        text = verdict([self.period(12, 8), self.period(5, 3, span="9 months"), self.period(6, 4, span="9 months")])
        self.assertIn("made more than the usual ones over 1.5 years: +12.0% against +8.0%", text)
        self.assertIn("won in both halves", text)

    def test_wins_one_half_is_called_a_fit(self):
        text = verdict([self.period(12, 8), self.period(9, 1), self.period(2, 7)])
        self.assertIn("most likely fitted to these prices", text)

    def test_loses(self):
        self.assertIn("made less than the usual ones", verdict([self.period(-3, 4)]))


if __name__ == "__main__":
    unittest.main()

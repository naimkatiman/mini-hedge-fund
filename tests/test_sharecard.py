"""The share card: a well-formed 1200x630 SVG whose headline says what the long replays found."""

import unittest
import xml.etree.ElementTree as ET

import support  # noqa: F401  (puts the project on sys.path)

from hedgefund.sharecard import REPO, headline, share_card_svg


def period(span, hold, trend, meanrev):
    return {"timeframe": "1d", "span": span, "benchmark_return_pct": hold, "strategies": [
        {"id": "trend", "name": "Trend Following", "return_pct": trend, "beat_hold": trend > hold},
        {"id": "meanrev", "name": "Mean Reversion", "return_pct": meanrev, "beat_hold": meanrev > hold}]}


def tally(trend, meanrev, of=4):
    return [{"id": "trend", "name": "Trend Following", "beat": trend, "of": of, "edge_points": 1},
            {"id": "meanrev", "name": "Mean Reversion", "beat": meanrev, "of": of, "edge_points": 0}]


class ShareCardTest(unittest.TestCase):
    def test_headlines(self):
        self.assertEqual(headline({"strategies": tally(3, 1), "periods": [1]}), "Trend follower beat buy-and-hold in 3 of 4 tests")
        self.assertEqual(headline({"strategies": tally(4, 1), "periods": [1]}), "Trend follower beat buy-and-hold every time")
        self.assertEqual(headline({"strategies": tally(0, 0), "periods": [1]}), "Buy-and-hold beat both robots every time")
        self.assertEqual(headline({}), "Do simple trading rules beat buy-and-hold?")

    def test_svg_is_well_formed_and_escaped(self):
        state = {"mode": "live", "strategies": [{"id": "trend", "name": "Trend Following"}, {"id": "meanrev", "name": "Mean Reversion"}],
                 "robustness": {"computed_at": "2026-12-20T12:00:00Z", "strategies": tally(3, 1),
                                "periods": [period("<7 days & more", 2.2, -0.8, -7.0), period("1.5 years", -36.8, 1.2, -6.9)]}}
        svg = share_card_svg(state)
        root = ET.fromstring(svg)
        self.assertEqual((root.get("width"), root.get("height")), ("1200", "630"))
        text = " ".join(t.text or "" for t in root.iter("{http://www.w3.org/2000/svg}text"))
        self.assertIn("1.5 years", text)
        self.assertIn("\u221236.8%  Hold", text)
        self.assertIn(REPO, text)
        self.assertIn("20 Dec 2026", text)
        self.assertIn("<7 days & more", text)  # escaped in the file, intact once parsed

    def test_empty_state_still_draws(self):
        root = ET.fromstring(share_card_svg({"mode": "demo", "strategies": [], "robustness": {"pending": True}}))
        text = " ".join(t.text or "" for t in root.iter("{http://www.w3.org/2000/svg}text"))
        self.assertIn("still running", text)
        self.assertIn("DEMO", text)


if __name__ == "__main__":
    unittest.main()

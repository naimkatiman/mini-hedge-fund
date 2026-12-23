"""--export: the dashboard as static files for a public track record."""

import json
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401  (puts the project on sys.path)

from hedgefund.engine import make_demo_engine
from hedgefund.export import badge_svg, export_site, headline

NOW = 1_797_000_030.0


class ExportTest(unittest.TestCase):
    def test_static_site_reads_state_json_and_cannot_reset(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as out:
            engine = make_demo_engine(tmp, now=NOW)
            engine.refresh_long_replays()
            files = export_site(engine.snapshot(), engine.all_trades(), Path(out), now=NOW)
            names = {f.name for f in files}
            self.assertEqual(names, {"index.html", "state.json", "trades.csv", "summary.json", "badge.svg", "share-card.svg"})
            page = (Path(out) / "index.html").read_text(encoding="utf-8")
            self.assertIn('<html lang="en" data-static="1">', page)
            for asset in ("static/app.js", "static/app.css", "static/chart.js", "static/surface.js", "static/fonts/barlow-400.woff2",
                          "static/fonts/OFL.txt"):
                self.assertTrue((Path(out) / asset).is_file(), asset)
            self.assertFalse((Path(out) / "static" / "index.html").exists())
            state = json.loads((Path(out) / "state.json").read_text(encoding="utf-8"))
            self.assertIsNone(state["status"]["next_update"])
            self.assertEqual(len(state["robustness"]["periods"]), 4)
            self.assertTrue((Path(out) / ".nojekyll").exists())
            self.assertTrue((Path(out) / "trades.csv").read_text(encoding="utf-8-sig").startswith("id,time,strategy"))

    def test_a_published_quote_is_recorded_not_live(self):
        """Regression: "stale" is fixed when the site is exported, so prices days old were still called Live."""
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as out:
            engine = make_demo_engine(tmp, now=NOW)
            export_site(engine.snapshot(), engine.all_trades(), Path(out), now=NOW)
            script = (Path(out) / "static" / "app.js").read_text(encoding="utf-8")
        quote = script.split("function quoteStatus(", 1)[1].split("\n}", 1)[0]
        self.assertIn('STATIC ? "Recorded" : "Live"', quote)
        self.assertEqual(quote.count('"Live"'), 1)  # never without asking whether the page is an export

    def test_headline_and_badge(self):
        state = {"mode": "live", "status": {"last_update": "2026-12-20T00:00:00Z"},
                 "account": {"inception": "2026-12-08T00:00:00Z", "return_pct": 3.0, "benchmark_return_pct": 1.8,
                             "equity": 10_300.0},
                 "strategies": [{"trades": 4}, {"trades": 6}], "robustness": {"verdict": "x"}}
        summary = headline(state, now=1_797_724_800.0)  # 2026-12-20 00:00 UTC
        self.assertEqual((summary["days"], summary["gap_points"], summary["trades"]), (12.0, 1.2, 10))
        badge = badge_svg(summary)
        self.assertIn("+1.2 pts, day 13", badge)
        self.assertIn("#2ea44f", badge)
        early = badge_svg(dict(summary, days=0.4, gap_points=0.3))
        self.assertIn("too early, day 1", early)
        self.assertIn("#6a737d", early)


if __name__ == "__main__":
    unittest.main()

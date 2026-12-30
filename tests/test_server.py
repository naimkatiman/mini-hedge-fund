"""HTTP server tests on an ephemeral port: a fake engine for edge cases, the real demo engine for the contract."""

import copy
import http.client
import io
import json
import math
import queue
import random
import re
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hedgefund import server  # noqa: E402

PAGE_FILES = ("index.html", "app.js", "chart.js", "surface.js", "app.css")

STATE_KEYS = {
    "version", "mode", "status", "account", "strategies", "markets", "positions",
    "trades", "equity_curve", "backtest", "robustness", "watch", "hunt", "events",
}


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _walk(rng, start, count, drift=0.0, vol=0.002):
    values, value = [], start
    for _ in range(count):
        value *= 1 + rng.gauss(drift, vol)
        values.append(round(value, 2))
    return values


def make_state(now=None, live_points=240, with_trades=True, mode="live", status="running"):
    """A realistic State dict following docs/DESIGN.md, deterministic for a given ``now``."""
    rng = random.Random(7)
    now = now or datetime(2026, 12, 20, 12, 1, tzinfo=timezone.utc)
    inception = now - timedelta(minutes=live_points)
    capital = 10000.0

    fund_live = _walk(rng, capital, live_points, 0.00008, 0.0009)
    bench_live = _walk(rng, capital, live_points, 0.00004, 0.0016)
    equity_curve = [
        {"t": iso(inception + timedelta(minutes=i)), "equity": e, "benchmark": b}
        for i, (e, b) in enumerate(zip(fund_live, bench_live))
    ]
    equity = fund_live[-1] if fund_live else capital
    benchmark = bench_live[-1] if bench_live else capital

    bars = 672
    replay_start = now - timedelta(minutes=15 * bars)
    fund_replay = _walk(rng, capital, bars, 0.00003, 0.0012)
    bench_replay = _walk(rng, capital, bars, -0.00001, 0.0025)
    replay_curve = [
        {"t": iso(replay_start + timedelta(minutes=15 * i)), "equity": e, "benchmark": b}
        for i, (e, b) in enumerate(zip(fund_replay, bench_replay))
    ]

    def ret(value):
        return round((value / capital - 1) * 100, 2)

    prices = {"BTC": 94215.5, "ETH": 3362.18, "SOL": 187.92, "GOLD": 3661.4}
    markets = []
    for symbol, display in (("BTC", "BTC/USD"), ("ETH", "ETH/USD"), ("SOL", "SOL/USD"), ("GOLD", "Gold (PAXG)")):
        spark = _walk(rng, prices[symbol] * 0.98, 96, 0.0002, 0.003)
        spark[-1] = prices[symbol]
        markets.append({
            "symbol": symbol, "display": display, "source": "demo" if mode == "demo" else "kraken",
            "price": prices[symbol], "change_24h_pct": round((spark[-1] / spark[0] - 1) * 100, 2),
            "updated": iso(now), "stale": False, "warming_up": None, "sparkline": spark,
            "indicators": {"ema_fast": round(prices[symbol] * 1.001, 2),
                           "ema_slow": round(prices[symbol] * 0.998, 2), "zscore": round(rng.uniform(-2.4, 2.1), 2)},
            "reference": None,
        })
    markets[1]["indicators"]["ema_fast"] = round(prices["ETH"] * 0.995, 2)
    markets[2]["source"] = "coinbase" if mode == "live" else markets[2]["source"]
    markets[3]["reference"] = {"source": "swissquote", "label": "XAU/USD spot", "price": 3657.8,
                               "basis_pct": 0.1, "stale": True, "updated": iso(now - timedelta(hours=40))}

    trades, positions = [], []
    if with_trades:
        reasons = [
            ("trend", "BTC", "buy", "EMA 20 crossed above EMA 50 (94,180 > 94,120)", None),
            ("meanrev", "SOL", "buy", "z-score -2.31 below -2 (price stretched under its 20-bar average)", None),
            ("meanrev", "SOL", "sell", "z-score back to 0.04 (reverted to mean)", 18.42),
            ("trend", "ETH", "buy", "EMA 20 crossed above EMA 50 (3,401 > 3,398)", None),
            ("trend", "ETH", "sell", "EMA 20 crossed below EMA 50 (3,360 < 3,371)", -21.07),
            ("meanrev", "GOLD", "buy", "z-score -2.08 below -2 (price stretched under its 20-bar average)", None),
        ]
        for index, (strategy, symbol, side, reason, pnl) in enumerate(reasons, start=1):
            price = prices[symbol] * (1 + rng.uniform(-0.01, 0.01))
            qty = round(1250 / price, 6)
            notional = round(qty * price, 2)
            trades.append({
                "id": index, "time": iso(inception + timedelta(minutes=30 * index)), "strategy": strategy,
                "symbol": symbol, "side": side, "qty": qty, "price": round(price, 2),
                "fee": round(notional * 0.0026, 2), "notional": notional, "realized_pnl": pnl, "reason": reason,
            })
        trades.reverse()
        for strategy, symbol, avg in (("trend", "BTC", 93950.0), ("meanrev", "GOLD", 3668.2)):
            qty = round(1250 / avg, 6)
            value = round(qty * prices[symbol], 2)
            pnl = round((prices[symbol] - avg) * qty, 2)
            positions.append({
                "strategy": strategy, "symbol": symbol, "qty": qty, "avg_price": avg, "price": prices[symbol],
                "market_value": value, "unrealized_pnl": pnl, "unrealized_pct": round(pnl / (qty * avg) * 100, 2),
                "opened": iso(inception + timedelta(minutes=30)),
            })

    messages = {
        "running": "All markets live",
        "degraded": "GOLD feed failed 3 times; other markets keep trading",
        "error": "All data sources failed: network unreachable. Retrying with backoff.",
        "starting": "Loading 7 days of 15-minute candles",
    }
    events = [{"time": iso(now - timedelta(minutes=2 * i)), "level": level, "message": message}
              for i, (level, message) in enumerate([
                  ("info", "Trend Following bought 0.013305 BTC: EMA 20 crossed above EMA 50"),
                  ("warning", "Kraken SOL candles failed 3 times; switched to Coinbase"),
                  ("info", "7-day replay finished: fund +1.80% vs buy-and-hold -0.60%"),
                  ("info", "Fund created with $10,000.00 paper money"),
              ])]
    return {
        "version": "1.0.0",
        "mode": mode,
        "status": {"state": status, "message": messages[status], "last_update": iso(now - timedelta(seconds=12)),
                   "next_update": iso(now + timedelta(seconds=48)), "poll_seconds": 60,
                   "consecutive_failures": 3 if status == "error" else 0},
        "account": {"starting_capital": capital, "equity": equity, "cash": round(equity - 2400, 2),
                    "exposure_pct": round(2400 / equity * 100, 1), "pnl": round(equity - capital, 2),
                    "return_pct": ret(equity), "fees_paid": 19.62, "max_drawdown_pct": -1.24,
                    "sharpe": 1.42 if live_points >= 30 else None, "inception": iso(inception),
                    "benchmark_return_pct": ret(benchmark), "day_change_pct": 0.41},
        "strategies": [
            {"id": "trend", "name": "Trend Following",
             "description": "Buys when the short-term average climbs above the long-term average, sells when it drops back.",
             "allocation": 5000.0, "equity": 5150.2, "pnl": 150.2, "return_pct": 3.0, "trades": 3 if with_trades else 0,
             "closed_trades": 1 if with_trades else 0, "win_rate": 0.0 if with_trades else None,
             "exposure_pct": 25.0 if with_trades else 0.0, "params": {"fast": 20, "slow": 50, "atr_stop": 3}},
            {"id": "meanrev", "name": "Mean Reversion",
             "description": "Buys when a price falls unusually far below its recent average, sells when it snaps back.",
             "allocation": 5000.0, "equity": 4962.4, "pnl": -37.6, "return_pct": -0.75, "trades": 3 if with_trades else 0,
             "closed_trades": 1 if with_trades else 0, "win_rate": 100.0 if with_trades else None,
             "exposure_pct": 24.6 if with_trades else 0.0, "params": {"window": 20, "entry_z": -2, "stop_pct": 4}},
        ],
        "markets": markets,
        "positions": positions,
        "trades": trades,
        "equity_curve": equity_curve,
        "backtest": {"from": replay_curve[0]["t"], "to": replay_curve[-1]["t"], "bars": bars, "timeframe": "15m",
                     "account": {"return_pct": ret(fund_replay[-1]), "max_drawdown_pct": -2.1, "trades": 14},
                     "benchmark_return_pct": ret(bench_replay[-1]),
                     "strategies": [
                         {"id": "trend", "return_pct": 2.5, "trades": 8, "win_rate": 50.0, "max_drawdown_pct": -1.9},
                         {"id": "meanrev", "return_pct": -0.4, "trades": 6, "win_rate": 66.7, "max_drawdown_pct": -2.6}],
                     "equity_curve": replay_curve,
                     "verdict": "Over the last 7 days the fund returned {:+.2f}% vs buy-and-hold {:+.2f}%.".format(
                         ret(fund_replay[-1]), ret(bench_replay[-1]))},
        "robustness": fake_robustness(),
        "watch": [],
        "hunt": None,
        "events": events,
    }


def fake_robustness():
    """A finished set of long replays: 7 days, 3 weeks, 3 months and 1.5 years."""
    def period(timeframe, span, days, hold, trend, meanrev, trades):
        def row(sid, name, value, count):
            return {"id": sid, "name": name, "return_pct": value, "trades": count, "win_rate": 50.0,
                    "max_drawdown_pct": -3.0, "beat_hold": value > hold}
        steps = 30
        return {"timeframe": timeframe, "span": span, "days": days, "from": "2025-06-01T00:00:00Z",
                "to": "2026-12-20T00:00:00Z", "bars": 567, "fund_return_pct": round((trend + meanrev) / 2, 2),
                "fund_max_drawdown_pct": -4.0, "benchmark_return_pct": hold,
                "strategies": [row("trend", "Trend Following", trend, trades), row("meanrev", "Mean Reversion", meanrev, trades)],
                "curve": [{"equity": round(10_000 * (1 + (trend + meanrev) / 200 * i / steps), 2),
                           "benchmark": round(10_000 * (1 + hold / 100 * i / steps), 2)} for i in range(steps + 1)]}
    periods = [period("15m", "7 days", 6.0, 1.3, 2.5, -0.4, 8), period("1h", "3 weeks", 23.6, 0.8, -5.8, -6.3, 50),
               period("4h", "3 months", 94.5, 4.2, -0.2, 2.4, 90), period("1d", "1.5 years", 567.0, -14.2, -9.0, 19.4, 115)]
    return {"computed_at": "2026-12-20T12:00:00Z", "periods": periods, "errors": {}, "pending": False,
            "strategies": [{"id": "trend", "name": "Trend Following", "beat": 2, "of": 4, "edge_points": 1.6},
                           {"id": "meanrev", "name": "Mean Reversion", "beat": 1, "of": 4, "edge_points": 22.1}],
            "verdict": "No strategy beat buy-and-hold in most periods tested (best: Trend Following, 2 of 4). "
                       "A good short replay can be luck."}


class FakeEngine:
    """Implements the engine surface the server uses: snapshot, subscribe/unsubscribe, reset, all_trades."""

    def __init__(self, state=None):
        self.state = state or make_state()
        self.subscribers = []
        self.reset_calls = 0
        self.lock = threading.Lock()

    def snapshot(self):
        with self.lock:
            return copy.deepcopy(self.state)

    def all_trades(self):
        return self.snapshot()["trades"]

    def subscribe(self):
        updates = queue.Queue(maxsize=5)
        with self.lock:
            self.subscribers.append(updates)
        return updates

    def unsubscribe(self, updates):
        with self.lock:
            if updates in self.subscribers:
                self.subscribers.remove(updates)

    def publish(self, state):
        """Simulate a tick: store the new state and push it to every subscriber."""
        with self.lock:
            self.state = state
            targets = list(self.subscribers)
        for updates in targets:
            if updates.full():
                updates.get_nowait()
            updates.put_nowait(copy.deepcopy(state))

    def reset(self):
        self.reset_calls += 1
        self.publish(make_state(live_points=0, with_trades=False))


class ServerTestCase(unittest.TestCase):
    def setUp(self):
        self.engine = FakeEngine()
        self.httpd = server.serve(self.engine, "127.0.0.1", 0, ping_seconds=0.2)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)

    def request(self, method, path, headers=None, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def reset_headers(self, **overrides):
        headers = {"X-MHF-Action": "reset", "Host": "127.0.0.1:%d" % self.port,
                   "Origin": "http://127.0.0.1:%d" % self.port, "Content-Length": "0"}
        headers.update(overrides)
        return {key: value for key, value in headers.items() if value is not None}


class PageAndJsonTests(ServerTestCase):
    def test_index_is_served_with_security_headers(self):
        status, headers, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertIn(b"Mini Hedge Fund", body)

    def test_page_never_calls_demo_data_real(self):
        """Regression: in demo mode the hero, chart and reset dialog said 'real prices'."""
        for name in PAGE_FILES:
            page = (Path(server.STATIC_DIR) / name).read_text(encoding="utf-8")
            for number, line in enumerate(page.splitlines(), start=1):
                for match in re.finditer(r"\breal\b", line, re.IGNORECASE):
                    rest = line[match.end():]
                    mode_aware = 'd.mode === "demo"' in line or "function dataWord" in line or "/**" in line
                    self.assertTrue(mode_aware or rest.startswith(" money") or "not real" in line,
                                    "%s line %d calls data real without checking the mode: %s" % (name, number, line.strip()))

    def test_strategy_table_gives_keyboard_focus_back_after_an_update(self):
        """Regression: each new figure replaced the table, and focus on "Details" or "Show on chart" was lost."""
        script = (Path(server.STATIC_DIR) / "app.js").read_text(encoding="utf-8")
        body = script.split("function renderStrategies(", 1)[1].split("\n}", 1)[0]
        before, after = body.split("setHtml(box.firstChild, html)", 1)
        self.assertIn('document.activeElement.closest("#strategies .btns button")', before)
        self.assertIn(".focus(", after)

    def test_page_makes_no_external_requests(self):
        for path in ["/"] + ["/static/" + name for name in PAGE_FILES if name != "index.html"]:
            status, _, body = self.request("GET", path)
            self.assertEqual(status, 200, path)
            page = body.decode("utf-8")
            for marker in ("http://", "https://", "//cdn", "@import", "fonts.googleapis"):
                self.assertNotIn(marker, page.replace("http://www.w3.org/2000/svg", ""), "%s: %s" % (path, marker))

    def test_static_files_are_served_with_their_types(self):
        """The split dashboard (CSS, ES modules, fonts) loads from static/."""
        expected = {
            "/static/app.css": "text/css",
            "/static/app.js": "text/javascript",
            "/static/chart.js": "text/javascript",
            "/static/surface.js": "text/javascript",
        }
        fonts = sorted((Path(server.STATIC_DIR) / "fonts").glob("*.woff2"))
        self.assertTrue(fonts)
        for font in fonts:
            expected["/static/fonts/" + font.name] = "font/woff2"
        for path, content_type in expected.items():
            status, headers, body = self.request("GET", path)
            self.assertEqual(status, 200, path)
            self.assertTrue(headers["Content-Type"].startswith(content_type), (path, headers["Content-Type"]))
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff", path)
            self.assertGreater(len(body), 0, path)

    def test_page_references_resolve(self):
        """Every static/... path named by the page, its styles and its modules exists (no broken split)."""
        for name in PAGE_FILES:
            text = (Path(server.STATIC_DIR) / name).read_text(encoding="utf-8")
            for ref in set(re.findall(r'(?:href|src)="static/([^"#?]+)"', text)):
                self.assertIsNotNone(server.resolve_static(ref), "%s names missing static/%s" % (name, ref))
            for ref in set(re.findall(r"""import\(?\s*(?:[\w*{}\s,]+from\s+)?["'](\./[^"']+)["']""", text)):
                self.assertIsNotNone(server.resolve_static(ref[2:]), "%s imports missing %s" % (name, ref))
            for ref in set(re.findall(r"url\(([^)#]+)\)", text)):
                self.assertIsNotNone(server.resolve_static(ref), "%s loads missing %s" % (name, ref))

    def test_state_has_every_schema_key(self):
        status, headers, body = self.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertIn("application/json", headers["Content-Type"])
        self.assertEqual(headers["Cache-Control"], "no-store")
        state = json.loads(body)
        self.assertEqual(set(state), STATE_KEYS)
        self.assertEqual(state["account"]["starting_capital"], 10000.0)

    def test_healthz(self):
        status, _, body = self.request("GET", "/healthz")
        self.assertEqual((status, json.loads(body)), (200, {"ok": True}))

    def test_non_finite_numbers_become_null(self):
        self.engine.state["account"]["sharpe"] = math.nan
        _, _, body = self.request("GET", "/api/state")
        self.assertIsNone(json.loads(body)["account"]["sharpe"])

    def test_unknown_paths_are_404_json(self):
        for method, path in (("GET", "/nope"), ("POST", "/api/state")):
            status, _, body = self.request(method, path, headers={"Content-Length": "0"})
            self.assertEqual(status, 404, path)
            self.assertFalse(json.loads(body)["ok"])

    def test_path_traversal_is_blocked(self):
        for path in ("/static/../server.py", "/static/../../fund.py", "/../hedgefund/server.py",
                     "/static/..%2fserver.py", "/static/%2e%2e/server.py", "/static/..\\server.py",
                     "/static/C:/Windows/win.ini", "/static//etc/passwd"):
            status, _, body = self.request("GET", path)
            self.assertEqual(status, 404, path)
            self.assertNotIn(b"import", body, path)

    def test_csv_export_lists_trades_oldest_first(self):
        status, headers, body = self.request("GET", "/api/export.csv")
        self.assertEqual(status, 200)
        self.assertIn("text/csv", headers["Content-Type"])
        self.assertIn("attachment", headers["Content-Disposition"])
        lines = body.decode("utf-8-sig").splitlines()
        self.assertEqual(lines[0], ",".join(server.CSV_COLUMNS))
        self.assertEqual(len(lines), 1 + len(self.engine.state["trades"]))
        self.assertTrue(lines[1].startswith("1,"))

    def test_share_card_is_an_svg_of_the_long_replays(self):
        status, headers, body = self.request("GET", "/api/share-card.svg")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "image/svg+xml")
        self.assertIn(b"1.5 years", body)
        self.assertTrue(body.startswith(b"<svg"))

    def test_csv_export_with_no_trades_is_header_only(self):
        self.engine.state["trades"] = []
        _, _, body = self.request("GET", "/api/export.csv")
        self.assertEqual(body.decode("utf-8-sig").splitlines(), [",".join(server.CSV_COLUMNS)])


class ResetTests(ServerTestCase):
    def test_reset_with_header_and_same_origin_returns_new_state(self):
        status, _, body = self.request("POST", "/api/reset", headers=self.reset_headers())
        self.assertEqual(status, 200)
        self.assertEqual(self.engine.reset_calls, 1)
        self.assertEqual(json.loads(body)["trades"], [])

    def test_reset_without_origin_is_allowed_for_local_tools(self):
        status, _, _ = self.request("POST", "/api/reset", headers=self.reset_headers(Origin=None))
        self.assertEqual(status, 200)

    def test_reset_without_action_header_is_refused(self):
        status, _, _ = self.request("POST", "/api/reset", headers=self.reset_headers(**{"X-MHF-Action": None}))
        self.assertEqual(status, 403)
        self.assertEqual(self.engine.reset_calls, 0)

    def test_reset_from_foreign_origin_is_refused(self):
        for origin in ("https://evil.example", "http://127.0.0.1:1", "null"):
            status, _, _ = self.request("POST", "/api/reset", headers=self.reset_headers(Origin=origin))
            self.assertEqual(status, 403, origin)
        self.assertEqual(self.engine.reset_calls, 0)

    def test_reset_with_rebound_host_is_refused(self):
        headers = self.reset_headers(Host="evil.example:%d" % self.port, Origin="http://evil.example:%d" % self.port)
        status, _, _ = self.request("POST", "/api/reset", headers=headers)
        self.assertEqual(status, 403)
        self.assertEqual(self.engine.reset_calls, 0)

    def test_rebound_host_cannot_read_the_fund(self):
        """Regression: only reset checked Host, so a DNS-rebinding page could read state and the CSV."""
        for path in ("/", "/api/state", "/api/export.csv", "/api/stream"):
            status, _, _ = self.request("GET", path, headers={"Host": "evil.example:%d" % self.port})
            self.assertEqual(status, 403, path)
        self.assertEqual(self.request("GET", "/healthz", headers={"Host": "localhost:%d" % self.port})[0], 200)

    def test_network_bind_accepts_ip_literals_but_not_hostnames(self):
        self.httpd.loopback_only = False  # as if bound to 0.0.0.0, without opening a LAN port in a test
        self.assertEqual(self.request("GET", "/healthz", headers={"Host": "192.168.1.5:%d" % self.port})[0], 200)
        self.assertEqual(self.request("GET", "/healthz", headers={"Host": "evil.example:%d" % self.port})[0], 403)

    def test_reset_cannot_be_triggered_by_get(self):
        status, _, _ = self.request("GET", "/api/reset")
        self.assertEqual(status, 404)
        self.assertEqual(self.engine.reset_calls, 0)


class StreamTests(ServerTestCase):
    def open_stream(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/api/stream")
        response = conn.getresponse()
        return conn, response

    @staticmethod
    def read_block(response):
        """Read one SSE block (up to a blank line), skipping the retry hint."""
        while True:
            lines = []
            while True:
                line = response.fp.readline().decode("utf-8")
                if line in ("\n", ""):
                    break
                lines.append(line.rstrip("\n"))
            if lines and not lines[0].startswith("retry:"):
                return lines

    def test_stream_sends_state_immediately_then_on_tick(self):
        conn, response = self.open_stream()
        try:
            self.assertEqual(response.status, 200)
            self.assertIn("text/event-stream", response.getheader("Content-Type"))
            first = self.read_block(response)
            self.assertEqual(first[0], "event: state")
            self.assertEqual(set(json.loads(first[1][len("data: "):])), STATE_KEYS)

            updated = make_state()
            updated["account"]["equity"] = 12345.67
            self.engine.publish(updated)
            block = self.read_block(response)
            while block[0].startswith(":"):
                block = self.read_block(response)
            self.assertEqual(json.loads(block[1][len("data: "):])["account"]["equity"], 12345.67)
        finally:
            conn.close()

    def test_stream_sends_ping_comments_when_idle(self):
        conn, response = self.open_stream()
        try:
            self.read_block(response)
            self.assertEqual(self.read_block(response), [": ping"])
        finally:
            conn.close()

    def test_client_disconnect_unsubscribes_without_crashing(self):
        conn, response = self.open_stream()
        self.read_block(response)
        self.assertEqual(len(self.engine.subscribers), 1)
        conn.close()
        response.close()
        deadline = time.monotonic() + 5
        while self.engine.subscribers and time.monotonic() < deadline:
            self.engine.publish(make_state())
            time.sleep(0.05)
        self.assertEqual(self.engine.subscribers, [])
        status, _, _ = self.request("GET", "/healthz")
        self.assertEqual(status, 200)


# Keys docs/DESIGN.md promises in each State JSON object (the engine may add more).
SPEC_KEYS = {
    "status": {"state", "message", "last_update", "next_update", "poll_seconds", "consecutive_failures"},
    "account": {"starting_capital", "equity", "cash", "exposure_pct", "pnl", "return_pct", "fees_paid",
                "max_drawdown_pct", "sharpe", "inception", "benchmark_return_pct", "day_change_pct"},
    "strategies": {"id", "name", "description", "allocation", "equity", "pnl", "return_pct", "trades",
                   "closed_trades", "win_rate", "exposure_pct", "params"},
    "markets": {"symbol", "display", "source", "price", "change_24h_pct", "updated", "stale", "warming_up",
                "sparkline", "indicators", "reference"},
    "positions": {"strategy", "symbol", "qty", "avg_price", "price", "market_value", "unrealized_pnl",
                  "unrealized_pct", "opened"},
    "trades": {"id", "time", "strategy", "symbol", "side", "qty", "price", "fee", "notional",
               "realized_pnl", "reason"},
    "equity_curve": {"t", "equity", "benchmark"},
    "backtest": {"from", "to", "bars", "timeframe", "account", "benchmark_return_pct", "strategies",
                 "equity_curve", "verdict"},
    "events": {"time", "level", "message"},
}


class RealEngineTests(unittest.TestCase):
    """The server in front of the real engine in demo mode: no fakes between page and fund."""

    def setUp(self):
        from hedgefund.engine import make_demo_engine

        self.tmp = tempfile.TemporaryDirectory()
        self.engine = make_demo_engine(self.tmp.name, now=datetime(2026, 12, 20, 12, 1, tzinfo=timezone.utc).timestamp())
        self.httpd = server.serve(self.engine, "127.0.0.1", 0, ping_seconds=0.2)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def test_strategy_lab_lists_settings_replays_and_refuses_nonsense(self):
        status, body = self.get("/api/lab")
        self.assertEqual(status, 200)
        form = json.loads(body)["robots"]
        self.assertEqual(set(form), {"trend1d", "breakout1d"})
        before = json.loads(self.get("/api/state")[1])["account"]
        status, body = self.get("/api/lab?robot=trend1d&fast=10&slow=30")
        self.assertEqual(status, 200)
        result = json.loads(body)
        self.assertEqual([p["label"] for p in result["periods"]], ["Whole replay", "First half", "Second half"])
        self.assertEqual(result["settings"]["fast"], 10)
        self.assertEqual(json.loads(self.get("/api/state")[1])["account"], before)  # the fund is untouched
        status, body = self.get("/api/lab?robot=trend1d&fast=60&slow=30")
        self.assertEqual(status, 400)
        self.assertIn("shorter than the slow one", json.loads(body)["error"])
        self.assertEqual(self.get("/api/lab?robot=../etc&fast=1")[0], 400)

    def get(self, path, method="GET", headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, headers=headers or {})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def assert_has_keys(self, row, name):
        missing = SPEC_KEYS[name] - set(row)
        self.assertFalse(missing, "%s is missing %s" % (name, sorted(missing)))

    def test_state_follows_the_design_contract(self):
        status, body = self.get("/api/state")
        self.assertEqual(status, 200)
        state = json.loads(body)
        self.assertEqual(set(state), STATE_KEYS)
        self.assertEqual(state["mode"], "demo")
        for name in ("status", "account", "backtest"):
            self.assert_has_keys(state[name], name)
        for name in ("strategies", "markets", "positions", "trades", "equity_curve", "events"):
            for row in state[name]:
                self.assert_has_keys(row, name)
        self.assertEqual([m["symbol"] for m in state["markets"]], ["BTC", "ETH", "SOL", "GOLD"])
        self.assertTrue(all(m["source"] == "demo" for m in state["markets"]))
        self.assertTrue(state["backtest"]["equity_curve"])
        for row in state["backtest"]["strategies"]:
            self.assertEqual(set(row), {"id", "return_pct", "trades", "win_rate", "max_drawdown_pct", "split", "bar_drift"})
        self.assertTrue(state["status"]["last_update"].endswith("Z"))

    def test_stream_sends_the_real_state_first(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("GET", "/api/stream")
            block = StreamTests.read_block(conn.getresponse())
            self.assertEqual(block[0], "event: state")
            self.assertEqual(json.loads(block[1][len("data: "):]), json.loads(server.to_json(self.engine.snapshot())))
        finally:
            conn.close()

    def test_csv_export_lists_every_trade(self):
        trades = self.engine.all_trades()
        status, body = self.get("/api/export.csv")
        self.assertEqual(status, 200)
        self.assertEqual(len(body.decode("utf-8-sig").splitlines()), 1 + len(trades))

    def test_reset_wipes_the_real_fund(self):
        headers = {"X-MHF-Action": "reset", "Origin": "http://127.0.0.1:%d" % self.port, "Content-Length": "0"}
        status, body = self.get("/api/reset", "POST", headers)
        self.assertEqual(status, 200)
        state = json.loads(body)
        self.assertEqual(state["trades"], [])
        self.assertEqual(state["account"]["fees_paid"], 0)
        self.assertIsNotNone(state["backtest"], "a reset keeps the replay")


class HelperTests(unittest.TestCase):
    def test_dropped_connections_are_not_reported_but_real_errors_are(self):
        httpd = server.serve(FakeEngine(), "127.0.0.1", 0)
        try:
            for error, reported in ((ConnectionAbortedError(10053, "aborted"), False),
                                    (BrokenPipeError(), False), (ValueError("bug"), True)):
                with mock.patch("sys.stderr", new_callable=io.StringIO) as stderr:
                    try:
                        raise error
                    except Exception:
                        httpd.handle_error(None, ("127.0.0.1", 1))
                self.assertEqual(bool(stderr.getvalue()), reported, error)
        finally:
            httpd.server_close()

    def test_resolve_static_stays_inside_static_dir(self):
        self.assertIsNotNone(server.resolve_static("index.html"))
        for name in ("../server.py", "..", "", "sub/../../server.py", "a\\b", "x\x00y"):
            self.assertIsNone(server.resolve_static(name), name)


if __name__ == "__main__":
    unittest.main()

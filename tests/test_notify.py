"""Trade alerts: what is said, when, and that a broken chat service never leaks the token or spams."""

import unittest
import urllib.error

import support  # noqa: F401  (puts the project on sys.path)

from hedgefund.market import DAY, TIMEFRAME
from hedgefund.notify import OUTAGE_POLLS, Notifier, from_env, trade_message


def state(trades=(), failures=0, status="running"):
    return {
        "mode": "live",
        "status": {"state": status, "message": "Every price source failed", "consecutive_failures": failures},
        "account": {"equity": 10_231.4, "return_pct": 2.31, "benchmark_return_pct": 1.11},
        "strategies": [{"id": "trend", "name": "Trend Following"}, {"id": "meanrev", "name": "Mean Reversion"}],
        "trades": list(reversed(trades)),  # newest first, like the State JSON
    }


BUY = {"id": 1, "strategy": "trend", "symbol": "BTC", "side": "buy", "qty": 0.021, "price": 47215.0,
       "realized_pnl": None, "reason": "EMA 20 crossed above EMA 50"}
SELL = {"id": 2, "strategy": "trend", "symbol": "BTC", "side": "sell", "qty": 0.021, "price": 48010.0,
        "realized_pnl": -3.5, "reason": "EMA 20 crossed below EMA 50"}


class Recorder:
    def __init__(self, fail=None):
        self.sent, self.fail = [], fail

    def __call__(self, url, payload):
        if self.fail:
            raise self.fail
        self.sent.append((url, payload))


class MessageTest(unittest.TestCase):
    def test_buy_and_sell_read_plainly(self):
        buy = trade_message(BUY, state())
        self.assertTrue(buy.startswith("Trend Following bought 0.021 BTC at $47,215.00."))
        self.assertIn("Why: EMA 20 crossed above EMA 50.", buy)
        self.assertIn("Paper fund: $10,231.40 (+2.31%), +1.20 points against buy-and-hold.", buy)
        self.assertIn("sold 0.021 BTC at $48,010.00, a loss of $3.50.", trade_message(SELL, state()))


class NotifierTest(unittest.TestCase):
    def make(self, post, **kw):
        errors = []
        notifier = Notifier("123:SECRET", "42", post=post, on_error=errors.append, **kw)
        return notifier, errors

    def test_only_new_trades_are_sent_in_order(self):
        post = Recorder()
        notifier, _ = self.make(post)
        notifier.observe(state([BUY]))  # trades made before alerts started are not announced
        notifier.observe(state([BUY, SELL, dict(SELL, id=3)]))
        notifier.flush()
        texts = [payload["text"] for _, payload in post.sent]
        self.assertEqual(len(texts), 2)
        self.assertIn("sold", texts[0])
        url, payload = post.sent[0]
        self.assertEqual(url, "https://api.telegram.org/bot123:SECRET/sendMessage")
        self.assertEqual(payload["chat_id"], "42")

    def test_reset_starts_again_without_announcing_old_trades(self):
        post = Recorder()
        notifier, _ = self.make(post)
        notifier.observe(state([BUY, SELL]))
        notifier.observe(state([]))  # reset: ids start again
        notifier.observe(state([BUY]))
        notifier.flush()
        self.assertEqual(len(post.sent), 1)

    def test_outage_once_then_recovery(self):
        post = Recorder()
        notifier, _ = self.make(post)
        notifier.observe(state())
        for failures in range(1, OUTAGE_POLLS + 3):
            notifier.observe(state(failures=failures, status="error"))
        notifier.observe(state(failures=0))
        notifier.flush()
        texts = [payload["text"] for _, payload in post.sent]
        self.assertEqual(len(texts), 2)
        self.assertIn("prices paused", texts[0])
        self.assertIn("prices are back", texts[1])

    def test_failures_are_reported_once_and_never_show_the_token(self):
        boom = urllib.error.HTTPError("https://api.telegram.org/bot123:SECRET/sendMessage", 401, "x", {}, None)
        notifier, errors = self.make(Recorder(fail=boom))
        notifier.start_from(state())
        notifier.observe(state([BUY]))
        notifier.observe(state([BUY, SELL]))
        notifier.flush()
        self.assertEqual(errors, ["Trade alert to Telegram failed: HTTP 401"])
        self.assertNotIn("SECRET", " ".join(errors))

    def test_near_level_heads_up_once_per_decision(self):
        post = Recorder()
        notifier, _ = self.make(post)
        row = {"strategy": "breakout1d", "symbol": "BTC", "side": "buy", "decides_at": "2026-12-24T00:00:00Z",
               "distance_pct": 0.6, "text": "Paper robot Daily Breakout, BTC: buys on a close above $97,410."}
        far = dict(row, symbol="ETH", distance_pct=4.0)
        for _ in range(3):
            notifier.observe(dict(state(), watch=[row, far]))
        notifier.observe(dict(state(), watch=[dict(row, decides_at="2026-12-25T00:00:00Z")]))
        notifier.flush()
        texts = [payload["text"] for _, payload in post.sent]
        self.assertEqual(len(texts), 2)  # once for each daily decision, never for the far one
        self.assertIn("0.6% from that level now", texts[0])
        self.assertTrue(texts[0].startswith("Paper robot"))

    def test_near_level_names_the_close_the_robot_decides_at(self):
        """Regression: the 15-minute robots were said to decide at the next daily close."""
        post = Recorder()
        notifier, _ = self.make(post)
        robots = [{"id": "trend", "name": "Trend Following", "timeframe": TIMEFRAME},
                  {"id": "trend1d", "name": "Daily Trend", "timeframe": DAY}]
        rows = [{"strategy": s["id"], "symbol": "BTC", "side": "buy", "decides_at": "2026-12-24T00:15:00Z",
                 "distance_pct": 0.6, "text": f"Paper robot {s['name']}, BTC: buys on a close above $97,410."} for s in robots]
        notifier.observe(dict(state(), strategies=robots, watch=rows))
        notifier.flush()
        texts = [payload["text"] for _, payload in post.sent]
        self.assertTrue(texts[0].endswith("The robot decides at the next 15-minute close."), texts[0])
        self.assertTrue(texts[1].endswith("The robot decides at the next daily close."), texts[1])

    def test_near_level_of_a_15_minute_robot_is_announced_once_a_day(self):
        """Regression: the decision time moves every 15 minutes, and each one sent the same heads-up again."""
        post = Recorder()
        notifier, _ = self.make(post)
        row = {"strategy": "trend", "symbol": "BTC", "side": "buy", "distance_pct": 0.6,
               "text": "Paper robot Trend Following, BTC: buys on a close above $97,410."}
        for when in ("2026-12-24T09:15:00Z", "2026-12-24T09:30:00Z", "2026-12-24T23:45:00Z", "2026-12-25T00:15:00Z"):
            notifier.observe(dict(state(), watch=[dict(row, decides_at=when)]))
        notifier.flush()
        self.assertEqual(len(post.sent), 2)  # one for each day, not one for each candle

    def test_webhook_payload_suits_discord_and_slack(self):
        post = Recorder()
        notifier = Notifier(webhook_url="https://hooks.example.invalid/x", post=post)
        self.assertEqual(notifier.describe(), "webhook")
        self.assertEqual(notifier.send_now("hello"), [])
        self.assertEqual(post.sent, [("https://hooks.example.invalid/x", {"content": "hello", "text": "hello"})])

    def test_off_without_settings(self):
        self.assertFalse(from_env({}).enabled)
        self.assertFalse(from_env({"MHF_TELEGRAM_TOKEN": "x"}).enabled)  # needs the chat id too
        self.assertEqual(from_env({"MHF_TELEGRAM_TOKEN": "x", "MHF_TELEGRAM_CHAT_ID": "1"}).describe(), "Telegram")


if __name__ == "__main__":
    unittest.main()

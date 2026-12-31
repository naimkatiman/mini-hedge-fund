"""Trade alerts: a short message to Telegram or any chat webhook when the paper fund trades.

Optional and off by default. Set either or both:

- ``MHF_TELEGRAM_TOKEN`` and ``MHF_TELEGRAM_CHAT_ID``: a Telegram bot (free, from @BotFather).
- ``MHF_WEBHOOK_URL``: a Discord, Slack or other incoming webhook that takes JSON.

Messages are sent from a background thread, so a slow or broken chat service never delays a
price check. A failed send is reported once in the activity feed and never retried in a loop.
The bot token is never printed or logged.
"""

from __future__ import annotations

import json
import queue
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable

from . import __version__
from .market import DAY

TELEGRAM_URL = "https://api.telegram.org/bot{token}/sendMessage"
SEND_TIMEOUT = 10
QUEUE_SIZE = 50
OUTAGE_POLLS = 5
NEAR_PCT = 1.0  # a heads-up when a paper robot's trigger level is this close to the price  # an outage is announced after this many failed price checks in a row


def _money(value: float) -> str:
    return f"${value:,.2f}"


def _qty(value: float) -> str:
    return f"{value:,.6f}".rstrip("0").rstrip(".")


def trade_message(trade: dict, state: dict) -> str:
    """One trade as one plain message, with the fund's standing after it."""
    names = {s["id"]: s["name"] for s in state.get("strategies", [])}
    who = names.get(trade["strategy"], trade["strategy"])
    verb = "bought" if trade["side"] == "buy" else "sold"
    line = f"{who} {verb} {_qty(trade['qty'])} {trade['symbol']} at {_money(trade['price'])}"
    if trade["side"] == "sell" and trade.get("realized_pnl") is not None:
        pnl = trade["realized_pnl"]
        line += f", {'a profit' if pnl >= 0 else 'a loss'} of {_money(abs(pnl))}"
    account = state["account"]
    gap = account["return_pct"] - account["benchmark_return_pct"]
    tag = "DEMO paper fund" if state.get("mode") == "demo" else "Paper fund"
    return (f"{line}.\nWhy: {trade.get('reason') or 'its rule fired'}.\n"
            f"{tag}: {_money(account['equity'])} ({account['return_pct']:+.2f}%), "
            f"{gap:+.2f} points against buy-and-hold.")


def near_message(row: dict, state: dict) -> str:
    """A heads-up that a paper robot is close to its rule: the rule itself, never a suggestion."""
    away = abs(row["distance_pct"])
    timeframe = next((s.get("timeframe") for s in state.get("strategies", []) if s["id"] == row["strategy"]), None) or DAY
    close = "daily" if timeframe >= DAY else f"{timeframe // 60}-minute"
    return f"{row['text']} The price is {away:.1f}% from that level now. The robot decides at the next {close} close."


def outage_message(state: dict) -> str:
    return f"Mini Hedge Fund: prices paused, no trades until they return. {state['status'].get('message', '')}".strip()


def recovery_message(state: dict) -> str:
    return "Mini Hedge Fund: prices are back and the fund is trading again."


def post_json(url: str, payload: dict, timeout: float = SEND_TIMEOUT) -> None:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "User-Agent": f"mini-hedge-fund/{__version__}"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        response.read()


def _reason(exc: BaseException) -> str:
    """Why a send failed, without the URL (a Telegram URL holds the bot token)."""
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"
    if isinstance(exc, urllib.error.URLError):
        return "can't connect"
    if isinstance(exc, TimeoutError):
        return "timed out"
    return type(exc).__name__


class Notifier:
    """Formats alerts from published states and sends them in order, off the caller's thread."""

    def __init__(self, telegram_token: str | None = None, telegram_chat: str | None = None,
                 webhook_url: str | None = None, post: Callable[[str, dict], None] = post_json,
                 on_error: Callable[[str], None] | None = None):
        self.targets: list[tuple[str, str, Callable[[str], dict]]] = []
        if telegram_token and telegram_chat:
            url = TELEGRAM_URL.format(token=urllib.parse.quote(telegram_token, safe=":"))
            self.targets.append(("Telegram", url, lambda text: {
                "chat_id": telegram_chat, "text": text, "disable_web_page_preview": True}))
        if webhook_url:
            # "content" for Discord, "text" for Slack, Mattermost and most others
            self.targets.append(("webhook", webhook_url, lambda text: {"content": text, "text": text}))
        self._post = post
        self._on_error = on_error
        self._failed: set[str] = set()  # targets whose last send failed (reported once)
        self._queue: queue.Queue = queue.Queue(maxsize=QUEUE_SIZE)
        self._thread: threading.Thread | None = None
        self._last_trade_id: int | None = None
        self._failures_seen = 0
        self._in_outage = False
        self._near_sent: set[tuple] = set()  # (robot, market, side, day of the decision) already announced

    @property
    def enabled(self) -> bool:
        return bool(self.targets)

    def describe(self) -> str:
        return " and ".join(name for name, _, _ in self.targets) or "off"

    # ----- what to say -----

    def observe(self, state: dict) -> None:
        """Queue alerts for whatever changed since the last state: new trades, an outage, a recovery."""
        if not self.enabled:
            return
        ids = [t["id"] for t in state.get("trades", [])]
        newest = max(ids + [0])
        if self._last_trade_id is None or newest < self._last_trade_id:  # first state, or the fund was reset
            self._last_trade_id = newest
        else:
            for trade in sorted((t for t in state["trades"] if t["id"] > self._last_trade_id), key=lambda t: t["id"]):
                self.send(trade_message(trade, state))
            self._last_trade_id = newest
        for row in state.get("watch") or []:
            distance = row.get("distance_pct")
            key = (row["strategy"], row["symbol"], row["side"], (row.get("decides_at") or "")[:10])
            if distance is not None and abs(distance) <= NEAR_PCT and key not in self._near_sent:
                self._near_sent.add(key)
                self.send(near_message(row, state))
        failures = state["status"].get("consecutive_failures", 0)
        if failures >= OUTAGE_POLLS and not self._in_outage and state["status"].get("state") == "error":
            self._in_outage = True
            self.send(outage_message(state))
        elif failures == 0 and self._in_outage:
            self._in_outage = False
            self.send(recovery_message(state))

    def start_from(self, state: dict) -> None:
        """Remember the trades already made, so only later ones are announced."""
        self._last_trade_id = max([t["id"] for t in state.get("trades", [])] + [0])

    # ----- sending -----

    def send(self, text: str) -> None:
        if not self.enabled:
            return
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="mini-hedge-fund-alerts", daemon=True)
            self._thread.start()
        try:
            self._queue.put_nowait(text)
        except queue.Full:
            pass  # a backlog this long means the chat service is down; the dashboard still has every trade

    def send_now(self, text: str) -> list[str]:
        """Send on this thread and return the failures (for ``--notify-test``)."""
        return [f"{name}: {error}" for name, error in self._deliver(text)]

    def flush(self, timeout: float = 15.0) -> None:
        """Wait for queued messages to go (used by ``--once`` before it exits)."""
        if self._thread and self._thread.is_alive():
            done = threading.Event()
            self._queue.put(done)
            done.wait(timeout)

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            if isinstance(item, threading.Event):
                item.set()
                continue
            for name, error in self._deliver(item):
                if self._on_error:
                    self._on_error(f"Trade alert to {name} failed: {error}")

    def _deliver(self, text: str) -> list[tuple[str, str]]:
        """Send to every target; return (target, reason) for new failures only."""
        failures = []
        for name, url, payload in self.targets:
            try:
                self._post(url, payload(text))
                self._failed.discard(name)
            except Exception as exc:
                if name not in self._failed:
                    failures.append((name, _reason(exc)))
                self._failed.add(name)
        return failures


def from_env(env, on_error: Callable[[str], None] | None = None) -> Notifier:
    def get(name):
        return (env.get(name) or "").strip() or None

    return Notifier(get("MHF_TELEGRAM_TOKEN"), get("MHF_TELEGRAM_CHAT_ID"), get("MHF_WEBHOOK_URL"), on_error=on_error)

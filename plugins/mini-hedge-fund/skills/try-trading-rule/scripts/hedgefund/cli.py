"""Command-line entry point: banner, terminal tick lines, ``--once`` and the live dashboard loop.

``python fund.py`` and the installed ``mini-hedge-fund`` command both call :func:`main`.
"""

from __future__ import annotations

import ipaddress
import json
import os
import queue
import shutil
import signal
import sys
import threading
import time
import webbrowser
from datetime import datetime, timezone

from . import __version__
from .config import Config, parse_args
from .engine import Engine
from .market import DemoFeed, MarketFeed
from .notify import Notifier, from_env
from .store import FundLock, FundLockedError, Store, StoreError

PORT_ATTEMPTS = 11  # the requested port plus the next 10
GREEN, RED, DIM, RESET = "\033[32m", "\033[31m", "\033[2m", "\033[0m"


# ----- terminal formatting -----

def use_color() -> bool:
    return sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def paint(text: str, code: str, color: bool) -> str:
    return f"{code}{text}{RESET}" if color else text


def signed(value, color: bool, suffix: str = "%") -> str:
    """'+2.31%' in green or '-0.60%' in red; 'n/a' for None."""
    if value is None:
        return "n/a"
    text = f"{value:+.2f}{suffix}"
    return paint(text, GREEN if value >= 0 else RED, color)


def plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def short_price(price) -> str:
    """47,215 / 1,562 / 57.9 / 0.4321, as in the terminal tick line."""
    if price is None:
        return "n/a"
    if price >= 1000:
        return f"{price:,.0f}"
    if price >= 10:
        return f"{price:.1f}"
    if price >= 1:
        return f"{price:.2f}"
    return f"{price:.4f}"


def local_clock(iso_time) -> str:
    if not iso_time:
        return "--:--:--"
    moment = datetime.strptime(iso_time, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return moment.astimezone().strftime("%H:%M:%S")


def tick_line(state: dict, new_trades: list, color: bool) -> str:
    """12:01:00  equity $10,231.40 (+2.31%)  BTC 47,215 ... | 1 trade: trend BUY 0.021 BTC @ 47,215"""
    account, status = state["account"], state["status"]
    parts = [local_clock(status["last_update"]),
             f"equity ${account['equity']:,.2f} ({signed(account['return_pct'], color)})"]
    parts += [f"{market['symbol']} {short_price(market['price'])}" for market in state["markets"]]
    line = "  ".join(parts)
    if state.get("mode") == "demo":
        line = "DEMO " + line
    if status["state"] in ("degraded", "error"):
        line += "  " + paint(f"[{status['state']}: {status['message']}]", RED, color)
    if new_trades:
        fills = "; ".join(f"{t['strategy']} {t['side'].upper()} {t['qty']:.4g} {t['symbol']} @ {short_price(t['price'])}"
                          for t in new_trades)
        line += f"  | {plural(len(new_trades), 'trade')}: {fills}"
    return line


def reference_text(reference: dict) -> str:
    """'[XAU/USD spot 3,657.80, basis +0.10%, market closed]' or the outage."""
    if reference.get("error"):
        return f"[{reference['label']} unavailable: {reference['error']}]"
    closed = ", market closed" if reference["stale"] else ""
    basis = "n/a" if reference["basis_pct"] is None else f"{reference['basis_pct']:+.2f}%"
    return f"[{reference['label']} {reference['price']:,.2f}, basis {basis}{closed}]"


def money_signed(value: float) -> str:
    return ("-" if value < 0 else "+") + f"${abs(value):,.2f}"


def spread_line(spread: dict | None) -> str | None:
    """The measured bid-ask half-spread against the slippage charged, in one line; None without data."""
    if not spread:
        return None
    worst = next((m for m in spread["markets"] if m["symbol"] == spread["worst"]), None)
    charged = f"{spread['charged_pct']:.3g}% is charged a side"
    if spread["verdict"] == "too_early" or worst is None:
        fewest = min(m["checks"] for m in spread["markets"])
        return f"measured on {plural(fewest, 'price check')} so far; {charged}"
    measured = f"{worst['symbol']} half-spread {worst['median_pct']:.3g}% (median of {worst['checks']} checks)"
    if spread["verdict"] == "covered":
        return f"{measured}; {charged}, which covers the quoted spread"
    return f"{measured}; only {charged}, so results may be too kind"


def summary(state: dict, color: bool) -> str:
    account, status, replay = state["account"], state["status"], state["backtest"]
    lines = [
        "",
        "Summary" + (" (DEMO data)" if state["mode"] == "demo" else ""),
        f"  Status       {status['state']}: {status['message']}",
        f"  Fund equity  ${account['equity']:,.2f} ({signed(account['return_pct'], color)})"
        f"   buy & hold {signed(account['benchmark_return_pct'], color)}   fees paid ${account['fees_paid']:,.2f}",
    ]
    split = account.get("split")
    if split:
        lines.append(f"  Came from    price moves {money_signed(split['price_moves'])}, fees {money_signed(split['fees'])},"
                     f" slippage {money_signed(split['slippage'])}")
    spread = spread_line(account.get("spread"))
    if spread:
        lines.append(f"  Spread       {spread}")
    replay_by_id = {row["id"]: row for row in (replay or {}).get("strategies", [])}
    for strategy in state["strategies"]:
        line = f"  {strategy['name']:<17} live {signed(strategy['return_pct'], color)}, {plural(strategy['trades'], 'trade')}"
        row = replay_by_id.get(strategy["id"])
        if row:
            win = "n/a" if row["win_rate"] is None else f"{row['win_rate']:.0f}%"
            line += f"  | replay {signed(row['return_pct'], color)}, {plural(row['trades'], 'trade')}, win rate {win}"
        gap = strategy.get("vs_replay")
        if gap and gap["verdict"] != "too_early":
            words = {"as_expected": "as the replay expected", "worse": "worse than the replay expected",
                     "better": "better than the replay expected"}[gap["verdict"]]
            line += f"  | {words} ({gap['low_pct']:+.2f}% to {gap['high_pct']:+.2f}%)"
        lines.append(line)
    lines.append(f"  Replay       {replay['verdict'] if replay else 'not available yet (waiting for candles)'}")
    for market in state["markets"]:
        text = (f"  {market['symbol']:<5} {short_price(market['price']):>9}  "
                f"24h {signed(market['change_24h_pct'], color)}  via {market['source']}")
        if market.get("error"):
            text += f"  ({market['error']})"
        if market.get("reference"):
            text += "  " + reference_text(market["reference"])
        lines.append(text)
    lines.append("Paper money only. Not financial advice.")
    return "\n".join(lines)


def make_notifier(engine: Engine) -> Notifier:
    def failed(message: str) -> None:
        engine.note("warning", message)
        print(message, file=sys.stderr)
    return from_env(os.environ, on_error=failed)


def banner(config: Config, engine: Engine, url=None, alerts: Notifier | None = None) -> str:
    mode = "DEMO (synthetic prices, no network)" if config.demo else "LIVE prices, paper money"
    lines = [f"Mini Hedge Fund {__version__}  (PAPER MONEY)",
             f"  Mode:      {mode}",
             f"  Markets:   {', '.join(engine.symbols)}",
             f"  Data dir:  {config.data_dir.resolve()}",
             f"  Fund:      {engine.startup_message()}"]
    if alerts is not None and alerts.enabled:
        lines.append(f"  Alerts:    {alerts.describe()}, on every trade")
    if url:
        lines.append(f"  Dashboard: {url}")
    return "\n".join(lines)


def saved_line(config: Config, engine: Engine) -> str:
    """The closing line: where the fund is saved, or a warning that the last save failed."""
    if engine.save_error:
        return (f"WARNING: the fund could not be saved ({engine.save_error}). "
                f"Changes since the last good save in {config.db_path.resolve()} are lost.")
    return f"Fund saved in {config.db_path.resolve()}. Run again to carry on."


def new_trades_since(state: dict, last_id: int) -> tuple[list, int]:
    """Trades newer than ``last_id``, oldest first, plus the new high-water id."""
    ids = [trade["id"] for trade in state["trades"]]
    if ids and max(ids) < last_id:  # the fund was reset: ids start again
        last_id = 0
    fresh = [trade for trade in reversed(state["trades"]) if trade["id"] > last_id]
    return fresh, max(ids + [last_id])


# ----- startup -----

def confirm_reset(config: Config) -> bool:
    """Delete the saved fund, asking first on a terminal unless --yes."""
    if not config.db_path.exists():
        return True
    if sys.stdin.isatty() and not config.yes:
        try:
            answer = input(f"Wipe the saved fund in {config.data_dir.resolve()}? This cannot be undone. [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            print("Reset cancelled; nothing was deleted.")
            return False
    try:
        Store.delete_files(config.db_path)
    except OSError as exc:
        print(f"Could not delete the saved fund: {exc}", file=sys.stderr)
        return False
    print("Saved fund deleted; starting a new one.")
    return True


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def open_server(engine: Engine, host: str, port: int):
    """Bind the dashboard on ``port`` or one of the next 10 ports."""
    from .server import serve  # imported lazily: --once never needs it

    last_error = None
    for candidate in range(port, port + PORT_ATTEMPTS) if port else [0]:
        try:
            return serve(engine, host, candidate)
        except OSError as exc:
            last_error = exc
    raise OSError(f"no free port between {port} and {port + PORT_ATTEMPTS - 1}: {last_error}")


def dashboard_url(host: str, port: int) -> str:
    shown = "127.0.0.1" if host in ("", "0.0.0.0") else ("[::1]" if host == "::" else host)
    if ":" in shown and not shown.startswith("["):
        shown = f"[{shown}]"
    return f"http://{shown}:{port}"


def stop_on_terminate() -> None:
    """Treat SIGTERM (and Ctrl+Break on Windows) like Ctrl+C, so every stop saves and summarizes."""
    def interrupt(signum, frame):
        raise KeyboardInterrupt

    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), interrupt)


def run_live(config: Config, engine: Engine, lock: FundLock) -> int:
    stop_on_terminate()
    try:
        server = open_server(engine, config.host, config.port)
    except OSError as exc:
        print(f"Could not start the dashboard: {exc}", file=sys.stderr)
        return 1
    url = dashboard_url(config.host, server.server_address[1])
    lock.note(url)
    if server.server_address[1] != config.port and config.port:
        print(f"Port {config.port} is busy; using {server.server_address[1]} instead.")
    alerts = make_notifier(engine)
    alerts.start_from(engine.snapshot())
    print(banner(config, engine, url, alerts))
    if not is_loopback(config.host):
        print("  WARNING:   the dashboard and its Reset button are open to your network, with no password.")
    print("Press Ctrl+C to stop. The fund is saved after every poll.\n")
    color = use_color()
    threading.Thread(target=server.serve_forever, name="mini-hedge-fund-http", daemon=True).start()
    updates = engine.subscribe()
    last_trade_id = max([t["id"] for t in engine.snapshot()["trades"]] + [0])
    last_poll = engine.snapshot()["status"].get("last_update")
    engine.start()
    if config.open_browser:
        webbrowser.open(url)
    try:
        while True:
            try:
                state = updates.get(timeout=0.5)
            except queue.Empty:
                continue
            trades, last_trade_id = new_trades_since(state, last_trade_id)
            polled = state["status"].get("last_update")
            if trades or polled != last_poll:  # one line per price check; a finished long replay publishes too
                print(tick_line(state, trades, color), flush=True)
                last_poll = polled
            alerts.observe(state)
    except KeyboardInterrupt:
        print("\nStopping...")
    finally:
        engine.unsubscribe(updates)
        engine.stop()
        server.shutdown()
        server.server_close()
    print(summary(engine.snapshot(), color))
    print(saved_line(config, engine))
    return 0


NO_TERMINAL_HELP = (
    "No terminal is attached, so here is the short way first: the dashboard starting now runs until it is stopped.\n"
    "For one answer that ends by itself, test a rule: python fund.py --try trend1d --set fast=10 --set slow=30 --json\n"
    "  (exit 0: it met the bar, 3: it did not; every try on the same prices is counted)\n"
    "Other one-shot commands: --once, --long-replay, --doctor. Add --serve to start the dashboard without this note."
)


def no_terminal() -> bool:
    """True when neither input nor output is a terminal, as for an AI agent or a script: a server would hang it."""
    def tty(stream) -> bool:
        try:
            if not (stream and stream.isatty()):
                return False
            if os.name == "nt":  # Windows calls the NUL device a terminal too; only a console answers this
                import ctypes
                import msvcrt
                mode = ctypes.c_uint32()
                handle = msvcrt.get_osfhandle(stream.fileno())
                return bool(ctypes.windll.kernel32.GetConsoleMode(ctypes.c_void_p(handle), ctypes.byref(mode)))
            return True
        except (AttributeError, ValueError, OSError):
            return False
    return not tty(sys.stdin) and not tty(sys.stdout)


OFFLINE_HINT = ("No price came through, so nothing traded. Run python fund.py --doctor to see what to fix, "
                "or python fund.py --demo to try it now on made-up prices.")


def run_once(config: Config, engine: Engine) -> int:
    alerts = make_notifier(engine)
    alerts.start_from(engine.snapshot())
    print(banner(config, engine, alerts=alerts))
    color = use_color()
    last_trade_id = max([t["id"] for t in engine.snapshot()["trades"]] + [0])
    state = engine.tick()
    alerts.observe(state)
    alerts.flush()
    trades, _ = new_trades_since(state, last_trade_id)
    print()
    print(tick_line(state, trades, color))
    print(summary(state, color))
    if engine.save_error:
        print(saved_line(config, engine))
        return 1
    if state["status"]["state"] == "error":
        if state["mode"] != "demo" and state["status"].get("last_good_update") is None:
            print(OFFLINE_HINT, file=sys.stderr)
        return 1
    return 0


def run_export(config: Config, engine: Engine) -> int:
    """``--export DIR``: one poll, the long replays, then the dashboard as static files (for GitHub Pages)."""
    from .export import export_site

    status = run_once(config, engine)
    try:
        engine.refresh_long_replays()
    except Exception as exc:  # the record is still worth publishing without them
        print(f"Long replays not available: {exc}", file=sys.stderr)
    from . import ledger

    state, trades = engine.snapshot(), engine.all_trades()
    record = config.data_dir / ledger.LEDGER_FILE
    try:
        line = ledger.update(record, state, trades, time.time())
        days = len(ledger.read(record))
        print(f"Day-by-day record: {line['day']} written, {days} day{'s' if days != 1 else ''} in {record}")
    except (OSError, ValueError) as exc:
        print(f"Could not write the day-by-day record: {exc}", file=sys.stderr)
        status = 1
    files = export_site(state, trades, config.export_dir)
    if record.exists():
        shutil.copyfile(record, config.export_dir / ledger.LEDGER_FILE)
    print(f"Exported {len(files)} files and the page assets to {config.export_dir}")
    return status


def run_hunter(config: Config) -> int:
    """``--hunt``: the strategy hunter, one idea after another until Ctrl+C or ``--budget``."""
    from .hunt import HUNT_DIR, run_hunt

    lock = FundLock(config.data_dir / HUNT_DIR)
    try:
        lock.acquire()  # two hunters on one log would count their tries twice
    except (FundLockedError, OSError):
        print(f"A strategy hunter is already running on {config.data_dir}. Stop it first.", file=sys.stderr)
        return 1
    stopping = threading.Event()
    try:
        run_hunt(config.data_dir, config.fee, config.slippage, budget=config.budget, stop=stopping.is_set,
                 out=lambda line: print(line, flush=True))
    except KeyboardInterrupt:
        from .hunt import Hunt
        summary = Hunt(config.data_dir, config.fee, config.slippage).summary()
        print(f"\nStopped. Tried {summary['tried']}, killed {summary['killed']}, survived {summary['survived']}. "
              "Run it again to carry on.")
    except (OSError, ValueError) as exc:
        print(f"The hunter stopped: {exc}", file=sys.stderr)
        return 1
    finally:
        lock.release()
    return 0


def run_approve(config: Config) -> int:
    """``--approve ID``: write down that you approve a ready survivor. Nothing is traded."""
    from .hunt import Hunt, HuntError

    try:
        entry = Hunt(config.data_dir, config.fee, config.slippage).approve(config.approve)
    except (HuntError, OSError) as exc:
        print(f"Not approved: {exc}", file=sys.stderr)
        return 1
    print(f"Approved {entry['id']} on {entry['at'][:10]} after {entry['paper']['days']} paper days "
          f"(Sharpe {entry['paper']['sharpe']}, {entry['paper']['return_pct']:+.1f}%).")
    print("Mini Hedge Fund has no connection to any broker or exchange, so nothing was traded. "
          "The rule and its numbers are in hunt/approvals.jsonl.")
    return 0


def run_verify(config: Config) -> int:
    """``--verify [FILE]``: check the chain of daily fingerprints, and with no FILE the fund's trades too."""
    from . import ledger

    path = config.verify
    if not path.exists():
        print(f"No day-by-day record at {path}. It is written by --export (the public track record).",
              file=sys.stderr)
        return 1
    try:
        entries = ledger.read(path)
    except (OSError, ValueError) as exc:
        print(f"Cannot read {path}: {exc}", file=sys.stderr)
        return 1
    trades = None
    if config.verify_fund and config.db_path.exists():
        try:
            trades = [trade.to_dict() for trade in Store(config.db_path).all_trades()]
        except (StoreError, OSError) as exc:
            print(f"Cannot open the saved fund, checking the record alone: {exc}", file=sys.stderr)
    problems = ledger.check(entries, trades)
    if not entries:
        print(f"{path} is empty.")
        return 1
    span = f"{entries[0]['day']} to {entries[-1]['day']}"
    days = f"{len(entries)} day{'s' if len(entries) != 1 else ''}"
    count = sum(len(entry["trades"]) for entry in entries)
    if problems:
        print(f"The record does not hold together ({days}, {span}):")
        for problem in problems:
            print(f"  {problem}")
        return 1
    against = " and matches the fund's trades" if trades is not None else ""
    print(f"OK: {days} ({span}) and {count} trade{'s' if count != 1 else ''}. Every day follows the one before{against}.")
    print("This shows the file was not edited line by line. It cannot show that nobody rebuilt it from scratch:")
    print("the dates GitHub shows for each day on the branch track-record-ledger are what outsiders can check.")
    return 0


def run_notify_test() -> int:
    """``--notify-test``: send one test message to the configured chats and say whether it arrived."""
    alerts = from_env(os.environ)
    if not alerts.enabled:
        print("No alerts are set up. Set MHF_TELEGRAM_TOKEN and MHF_TELEGRAM_CHAT_ID, or MHF_WEBHOOK_URL "
              "(see the README, \"Trade alerts\").", file=sys.stderr)
        return 1
    failures = alerts.send_now("Mini Hedge Fund: test alert. Trades from your paper fund will arrive here.")
    for failure in failures:
        print(f"Could not send: {failure}", file=sys.stderr)
    if not failures:
        print(f"Test alert sent to {alerts.describe()}.")
    return 1 if failures else 0


def long_replay_json(state: dict, config: Config) -> dict:
    """``--long-replay --json``: the answer first, then each candle size, small enough for an AI agent."""
    if not state["periods"]:
        return {"tool": "mini-hedge-fund --long-replay", "version": __version__,
                "error": "No candles came through, so there is nothing to replay ("
                         + "; ".join(f"{size}: {text}" for size, text in state["errors"].items()) + ").",
                "fix": "Run python fund.py --doctor to see which price source is blocked, or add --demo for "
                       "made-up prices. It never switches to made-up prices by itself.", "paper_only": True}
    return {
        "tool": "mini-hedge-fund --long-replay",
        "version": __version__,
        "summary": state["verdict"],
        "periods": [
            {"candles": p["timeframe"], "span": p["span"], "from": p.get("from"), "to": p.get("to"),
             "holding_return_pct": p["benchmark_return_pct"],
             "robots": [{"name": r["name"], "return_pct": r["return_pct"], "beat_holding": r["beat_hold"],
                         "trades": r["trades"]} for r in p["strategies"]]}
            for p in state["periods"]
        ],
        "left_out": state["errors"],
        "costs": {"fee_pct_per_side": round(config.fee * 100, 3), "slippage_pct_per_side": round(config.slippage * 100, 3)},
        "prices": {"markets": list(config.symbols), "synthetic": config.demo,
                   "source": "made-up demo prices" if config.demo else "Kraken, with Coinbase and Binance as backups"},
        "next_step": "Test one rule with your own settings: python fund.py --try trend1d --set fast=10 --json",
        "paper_only": True,
    }


def run_long_replay(config: Config, feed) -> int:
    """``--long-replay``: the same strategies, fees and slippage on four candle sizes. No fund is touched."""
    from .market import DAY
    from .robustness import compute, format_table
    from .strategies import STRATEGIES

    mode = "DEMO prices" if config.demo else "LIVE prices"
    if not config.json:
        print(f"Mini Hedge Fund {__version__}  long replay  ({mode}, paper money)")
        print(f"  Markets: {', '.join(config.symbols)}   Starting money: ${config.capital:,.0f}")
        print("  Downloading candles...", flush=True)
    state = compute(feed, list(config.symbols), list(STRATEGIES), config.capital, config.fee, config.slippage)
    if config.json:
        print(json.dumps(long_replay_json(state, config), indent=2))
    else:
        print()
        print(format_table(state, demo=config.demo, traded="1d" if all(s.timeframe == DAY for s in STRATEGIES) else None))
    if config.card_path and state["periods"]:
        from .sharecard import share_card_svg
        card = {"mode": "demo" if config.demo else "live", "robustness": state,
                "strategies": [{"id": s.id, "name": s.name} for s in STRATEGIES]}
        config.card_path.parent.mkdir(parents=True, exist_ok=True)
        config.card_path.write_text(share_card_svg(card), encoding="utf-8")
        if not config.json:
            print(f"Saved the picture to {config.card_path}")
    return 0 if state["periods"] else 1


def main(argv=None, prog: str = "mini-hedge-fund") -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # never crash on a console that cannot print a character
        except (AttributeError, ValueError):
            pass
    config = parse_args(argv, prog=prog)
    if config.doctor:
        from .doctor import run_doctor
        return run_doctor(config, as_json=config.json)
    if config.notify_test:
        return run_notify_test()
    if config.hunt:
        return run_hunter(config)
    if config.approve:
        return run_approve(config)
    if config.verify is not None:  # reads files only: no lock, no prices
        return run_verify(config)
    if config.try_robot:  # reads prices only: no fund, no lock, no server
        from .trial import run_try
        feed = DemoFeed(seed=config.seed) if config.demo else MarketFeed(twelve_data_key=config.twelve_data_key)
        return run_try(config, feed, config.try_robot, config.try_settings, config.json)
    if config.long_replay:  # reads prices only: no fund, no lock, no server
        feed = DemoFeed(seed=config.seed) if config.demo else MarketFeed(twelve_data_key=config.twelve_data_key)
        return run_long_replay(config, feed)
    if not (config.once or config.export_dir or config.serve) and no_terminal():
        # a script, a service or an AI agent: say how to get one answer that ends, then start as asked
        # (refusing to start broke nohup, services and the site's daily start check)
        print(NO_TERMINAL_HELP, file=sys.stderr, flush=True)
    lock = FundLock(config.data_dir)
    try:
        lock.acquire()  # one process per fund, or two would overwrite each other's trades
    except (FundLockedError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 1
    try:
        if config.reset and not confirm_reset(config):
            return 1
        try:
            store = Store(config.db_path)
            feed = DemoFeed(seed=config.seed) if config.demo else MarketFeed(twelve_data_key=config.twelve_data_key)
            engine = Engine(config, feed, store)
        except (StoreError, OSError) as exc:
            print(f"Cannot open the saved fund: {exc}", file=sys.stderr)
            return 1
        if config.export_dir:
            return run_export(config, engine)
        return run_once(config, engine) if config.once else run_live(config, engine, lock)
    finally:
        lock.release()

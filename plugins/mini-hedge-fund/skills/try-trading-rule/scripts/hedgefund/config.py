"""Runtime configuration: command-line options with environment-variable overrides."""

from __future__ import annotations

import argparse
import difflib
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__

ALL_SYMBOLS = ("BTC", "ETH", "SOL", "GOLD")
MIN_INTERVAL = 15
DEFAULT_PORT = 8765
DEFAULT_INTERVAL = 60
DEFAULT_CAPITAL = 10_000.0
TAKER_FEE = 0.0026
SLIPPAGE = 0.0005
DEMO_SEED = 42
DATA_DIR = "data"
DEMO_DATA_DIR = "data/demo"  # demo runs never share a fund or candle cache with the live fund


@dataclass
class Config:
    """Everything the app needs to know at startup. Defaults match the design spec."""

    host: str = "127.0.0.1"
    port: int = DEFAULT_PORT
    interval: int = DEFAULT_INTERVAL
    symbols: list[str] = field(default_factory=lambda: list(ALL_SYMBOLS))
    capital: float = DEFAULT_CAPITAL
    reset: bool = False
    yes: bool = False
    demo: bool = False
    open_browser: bool = True
    data_dir: Path = field(default_factory=lambda: Path("data"))
    once: bool = False
    long_replay: bool = False
    notify_test: bool = False
    doctor: bool = False
    card_path: Path | None = None
    export_dir: Path | None = None
    hunt: bool = False  # --hunt: look for new rules, around the clock or --budget of them
    budget: int | None = None
    approve: str | None = None  # --approve ID: record your approval of a ready survivor
    verify: Path | None = None  # --verify: check the day-by-day record (this file, or the fund's own)
    verify_fund: bool = False  # --verify with no file: also compare it with the fund's trades
    twelve_data_key: str | None = None
    fee: float = TAKER_FEE
    slippage: float = SLIPPAGE
    seed: int = DEMO_SEED
    try_robot: str | None = None  # --try ROBOT: test one daily rule, print the answer and exit
    try_settings: list[str] = field(default_factory=list)  # --set name=value, with --try
    json: bool = False  # --json: print the --try answer as JSON for programs and AI agents
    serve: bool = False  # --serve: start the dashboard even with no terminal attached

    @property
    def db_path(self) -> Path:
        return self.data_dir / "fund.db"


def parse_symbols(text: str) -> list[str]:
    """Turn "btc, eth" into ["BTC", "ETH"], keeping order and rejecting unknown symbols."""
    symbols: list[str] = []
    for part in text.split(","):
        symbol = part.strip().upper()
        if not symbol:
            continue
        if symbol not in ALL_SYMBOLS:
            raise ValueError(f"unknown symbol {symbol!r} (choose from {','.join(ALL_SYMBOLS)})")
        if symbol not in symbols:
            symbols.append(symbol)
    if not symbols:
        raise ValueError("no symbols given")
    return symbols


class Parser(argparse.ArgumentParser):
    """argparse, with the closest option named for a typo, and the error as JSON when --json was asked for.

    An AI agent that passes --json reads stdout, so a bad command answers there too (exit 2 as before)."""

    wants_json = False

    def error(self, message: str):
        if message.startswith("unrecognized arguments:"):
            options = [opt for action in self._actions for opt in action.option_strings if opt.startswith("--")]
            for word in message.split(":", 1)[1].split():
                close = difflib.get_close_matches(word.split("=")[0], options, n=1)
                if close:
                    message += f" (did you mean {close[0]}?)"
                    break
        if self.wants_json:
            run = f"python {self.prog}" if self.prog.endswith(".py") else self.prog
            print(json.dumps({"tool": self.prog, "error": message[:1].upper() + message[1:],
                              "fix": f"Run {run} --help to see every option. Example: --try trend1d --set fast=10 --json",
                              "paper_only": True}, indent=2))
            self.exit(2)
        super().error(message)


def build_parser(prog: str | None = None) -> argparse.ArgumentParser:
    parser = Parser(
        prog=prog,
        description="Paper-trade simple strategies on live prices and compare them to buy-and-hold.",
    )
    parser.add_argument("--version", action="version", version=f"mini-hedge-fund {__version__}")
    parser.add_argument("--host", default=None, help="address to listen on (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="dashboard port (default 8765)")
    parser.add_argument("--interval", type=int, default=None, help="seconds between polls (min 15, default 60)")
    parser.add_argument("--symbols", default=None, help="comma-separated markets (default BTC,ETH,SOL,GOLD)")
    parser.add_argument("--capital", type=float, default=None, help="starting money for a new fund (default 10000)")
    parser.add_argument("--reset", action="store_true", help="wipe the saved fund and start fresh")
    parser.add_argument("--yes", action="store_true", help="do not ask for confirmation on --reset")
    parser.add_argument("--demo", action="store_true", help="synthetic prices, no network, labelled DEMO")
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser")
    parser.add_argument("--data-dir", default=None,
                        help="folder for the saved fund (default ./data, or ./data/demo with --demo)")
    parser.add_argument("--once", action="store_true", help="one poll, print a summary and exit")
    parser.add_argument("--export", default=None, metavar="DIR",
                        help="one poll, then write the dashboard as static files to DIR (a public track record)")
    parser.add_argument("--card", default=None, metavar="FILE",
                        help="with --long-replay: also save the result as a 1200x630 picture (SVG) to FILE")
    parser.add_argument("--doctor", action="store_true",
                        help="check Python, the data folder, the port, the clock and every price source, then exit")
    parser.add_argument("--hunt", action="store_true",
                        help="hunt for new daily rules: propose, test with fees, kill what fails on held-back prices, "
                             "paper trade the survivors. Runs until stopped (Ctrl+C), or --budget ideas")
    parser.add_argument("--budget", type=int, default=None, metavar="N", help="with --hunt: stop after N ideas")
    parser.add_argument("--approve", default=None, metavar="ID",
                        help="record your approval of a hunted rule that is ready after paper trading, then exit. "
                             "Nothing is traded: Mini Hedge Fund never places a real order")
    parser.add_argument("--verify", nargs="?", const="", default=None, metavar="FILE",
                        help="check that the day-by-day record (ledger.jsonl) was not changed after it was written, "
                             "then exit; with no FILE, the one in the data folder, checked against the fund too")
    parser.add_argument("--notify-test", action="store_true",
                        help="send one test trade alert (Telegram or webhook, set by environment variables) and exit")
    parser.add_argument("--try", dest="try_robot", default=None, metavar="ROBOT",
                        help="test one daily rule (trend1d or breakout1d) against buying and holding, after fees, "
                             "print the answer and exit. Change its settings with --set. Every try on the same "
                             "prices is counted, so the luck figure stays honest. Exit 0: met the bar, 3: did not")
    parser.add_argument("--set", dest="try_settings", action="append", default=[], metavar="NAME=VALUE",
                        help="with --try: a setting to change, such as --set fast=10 (repeat for more)")
    parser.add_argument("--json", action="store_true",
                        help="with --try, --doctor or --long-replay: print the answer as JSON")
    parser.add_argument("--serve", action="store_true",
                        help="start the dashboard even when no terminal is attached (otherwise a run with no "
                             "terminal and nothing else to do prints how to use --try and stops)")
    parser.add_argument("--long-replay", action="store_true",
                        help="replay the strategies on 15m, 1h, 4h and daily candles, print a table and exit")
    return parser


def parse_args(argv: list[str] | None = None, env: dict[str, str] | None = None,
               prog: str | None = None) -> Config:
    """Build a Config from argv and env. Explicit options beat env vars, which beat defaults."""
    env = os.environ if env is None else env
    parser = build_parser(prog)
    parser.wants_json = "--json" in (sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(argv)

    def pick(option, env_name, convert, default):
        if option is not None:
            return option
        raw = env.get(env_name, "").strip()
        if not raw:
            return default
        try:
            return convert(raw)
        except ValueError:
            parser.error(f"invalid {env_name}={raw!r}")

    port = pick(args.port, "MHF_PORT", int, DEFAULT_PORT)
    interval = pick(args.interval, "MHF_INTERVAL", int, DEFAULT_INTERVAL)
    data_dir = pick(args.data_dir, "MHF_DATA_DIR", str, DEMO_DATA_DIR if args.demo else DATA_DIR)
    try:
        symbols = parse_symbols(pick(args.symbols, "MHF_SYMBOLS", str, ",".join(ALL_SYMBOLS)))
    except ValueError as exc:
        parser.error(str(exc))
    if not 0 <= port <= 65535:
        parser.error(f"port must be between 0 and 65535, got {port}")
    if interval < MIN_INTERVAL:
        parser.error(f"interval must be at least {MIN_INTERVAL} seconds, got {interval}")
    if args.budget is not None and not args.hunt:
        parser.error("--budget only works with --hunt")
    if args.budget is not None and args.budget < 1:
        parser.error("--budget must be at least 1")
    if args.try_settings and not args.try_robot:
        parser.error("--set only works with --try, for example --try trend1d --set fast=10")
    if args.json and not (args.try_robot or args.doctor or args.long_replay):
        parser.error("--json works with --try, --doctor and --long-replay, for example --try trend1d --json")
    if args.card and not args.long_replay:
        parser.error("--card only works with --long-replay")
    capital = DEFAULT_CAPITAL if args.capital is None else args.capital
    if capital <= 0:
        parser.error("capital must be positive")

    return Config(
        host=args.host or "127.0.0.1",
        port=port,
        interval=interval,
        symbols=symbols,
        capital=capital,
        reset=args.reset,
        yes=args.yes,
        demo=args.demo,
        open_browser=not args.no_browser,
        data_dir=Path(data_dir).expanduser(),
        once=args.once,
        long_replay=args.long_replay,
        notify_test=args.notify_test,
        doctor=args.doctor,
        card_path=Path(args.card).expanduser() if args.card else None,
        export_dir=Path(args.export).expanduser() if args.export else None,
        hunt=args.hunt,
        budget=args.budget,
        approve=args.approve,
        verify=(Path(args.verify).expanduser() if args.verify else Path(data_dir).expanduser() / "ledger.jsonl")
        if args.verify is not None else None,
        verify_fund=args.verify == "",
        twelve_data_key=env.get("TWELVE_DATA_API_KEY", "").strip() or None,
        try_robot=args.try_robot,
        try_settings=list(args.try_settings),
        json=args.json,
        serve=args.serve,
    )

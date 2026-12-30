"""Market data: Kraken (primary), Coinbase (fallback), Swissquote (gold reference),
Twelve Data (optional real XAU/USD) and a seeded offline DemoFeed.

Every feed offers the same small interface used by the engine:
``quotes(symbols)``, ``candles(symbol)``, ``reference(symbol)``, ``source(symbol)``,
``display(symbol)`` and ``drain_events()``.
"""

from __future__ import annotations

import json
import math
import random
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Iterable

from . import __version__

TIMEFRAME = 15 * 60
HTTP_TIMEOUT = 10
USER_AGENT = f"mini-hedge-fund/{__version__}"
KRAKEN_FAILURES_BEFORE_FALLBACK = 3
REFERENCE_STALE_SECONDS = 3600
TWELVE_DATA_CACHE_SECONDS = 300
CLOSE_MARGIN_SECONDS = 15  # a candle counts as closed this long after its end, in case the local clock runs fast
FALLBACK_MAX_LAG_SECONDS = 2 * TIMEFRAME  # a Coinbase page whose newest candle is older than this is stale
DAY = 86_400

KRAKEN_OHLC_URL = "https://api.kraken.com/0/public/OHLC?pair={pair}&interval=15"
KRAKEN_HISTORY_URL = "https://api.kraken.com/0/public/OHLC?pair={pair}&interval={minutes}"
KRAKEN_TICKER_URL = "https://api.kraken.com/0/public/Ticker?pair={pairs}"
COINBASE_CANDLES_URL = "https://api.exchange.coinbase.com/products/{product}/candles?granularity=900"
COINBASE_HISTORY_URL = "https://api.exchange.coinbase.com/products/{product}/candles?granularity={seconds}"
# Binance's public market-data mirror: no key, and reachable from many networks that block the others
BINANCE_KLINES_URL = "https://data-api.binance.vision/api/v3/klines?symbol={pair}&interval={interval}&limit={limit}"
BINANCE_INTERVALS = {900: "15m", 3_600: "1h", 14_400: "4h", 86_400: "1d"}
BINANCE_LIMIT = 720  # the same number of candles Kraken returns, so replays cover the same span
SWISSQUOTE_URL = "https://forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/XAU/USD"
TWELVE_DATA_URL = (
    "https://api.twelvedata.com/time_series?symbol=XAU/USD&interval=15min"
    "&outputsize=700&timezone=UTC&apikey={key}"
)

# Longer candles for the long replays: name -> (seconds per candle, plain-English span of ~720 of them).
# Kraken returns its newest 720 candles at any interval; Coinbase (fallback) has no 4-hour candles.
HISTORY_TIMEFRAMES = {
    "1h": 3_600,
    "4h": 14_400,
    "1d": 86_400,
}
COINBASE_GRANULARITIES = {3_600, 86_400}


@dataclass(frozen=True)
class Candle:
    """One 15-minute bar. ``t`` is the bar's open time in epoch seconds."""

    t: int
    o: float
    h: float
    l: float  # noqa: E741 - OHLC naming is clearer than avoiding the letter l
    c: float
    v: float = 0.0


@dataclass(frozen=True)
class Quote:
    """Latest price for a symbol. ``open`` is an earlier price used for a change figure when no
    candle history is available (Kraken's ``o`` is the 00:00 UTC open, not 24 hours ago)."""

    price: float
    open: float | None
    t: float
    bid: float | None = None  # best bid and ask, where the feed gives them (Kraken's ticker does)
    ask: float | None = None

    @property
    def change_pct(self) -> float | None:
        if not self.open:
            return None
        return (self.price / self.open - 1) * 100


@dataclass(frozen=True)
class Reference:
    """A price shown for comparison only (never traded), e.g. Swissquote XAU/USD spot."""

    price: float
    t: float
    stale: bool


@dataclass(frozen=True)
class SymbolSpec:
    symbol: str
    display: str
    kraken_pair: str
    kraken_key: str  # Kraken renames some pairs in responses, e.g. XBTUSD -> XXBTZUSD
    coinbase_product: str | None
    binance_pair: str | None = None  # priced in USDT, a dollar stablecoin that usually trades within 0.1% of USD


SYMBOLS = {
    "BTC": SymbolSpec("BTC", "BTC/USD", "XBTUSD", "XXBTZUSD", "BTC-USD", "BTCUSDT"),
    "ETH": SymbolSpec("ETH", "ETH/USD", "ETHUSD", "XETHZUSD", "ETH-USD", "ETHUSDT"),
    "SOL": SymbolSpec("SOL", "SOL/USD", "SOLUSD", "SOLUSD", "SOL-USD", "SOLUSDT"),
    "GOLD": SymbolSpec("GOLD", "Gold (PAXG)", "PAXGUSD", "PAXGUSD", None, "PAXGUSDT"),
}
SOURCE_LABELS = {"kraken": "Kraken", "coinbase": "Coinbase", "binance": "Binance", "twelvedata": "Twelve Data",
                 "swissquote": "Swissquote", "demo": "Demo"}


class FeedError(Exception):
    """A data source answered badly or not at all. The message is safe to show users."""


# ----- HTTP -----

def http_get_json(url: str, timeout: float = HTTP_TIMEOUT):
    """GET a URL and decode JSON, with a timeout and our User-Agent. Raises FeedError."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception as exc:  # every failure becomes one readable message
        raise FeedError(describe_error(exc)) from exc


def describe_error(exc: BaseException) -> str:
    """Short, human-readable reason for a failed request."""
    if isinstance(exc, FeedError):
        return str(exc)
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"
    if isinstance(exc, TimeoutError):
        return "timed out"
    if isinstance(exc, urllib.error.URLError):
        if isinstance(exc.reason, TimeoutError):
            return "timed out"
        if isinstance(exc.reason, OSError) and not isinstance(exc.reason, ssl.SSLError):
            return "can't connect"  # refused, no route, DNS failure: almost always no internet
        return f"network error ({exc.reason})"
    if isinstance(exc, ValueError):
        return "unreadable response"
    return f"{type(exc).__name__}: {exc}"


# ----- parsers (pure, tested against captured responses) -----

def _kraken_result(payload) -> dict:
    if not isinstance(payload, dict):
        raise FeedError("unexpected response")
    errors = payload.get("error") or []
    if errors:
        raise FeedError("; ".join(str(e) for e in errors))
    result = payload.get("result")
    if not isinstance(result, dict):
        raise FeedError("response has no result")
    return result


def parse_kraken_ohlc(payload) -> list[Candle]:
    """Closed candles, oldest first. The last row is the still-forming candle and is dropped."""
    result = _kraken_result(payload)
    keys = [key for key in result if key != "last"]
    if len(keys) != 1:
        raise FeedError("unexpected OHLC response")
    try:
        rows = result[keys[0]][:-1]
        return [Candle(int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[6])) for r in rows]
    except (TypeError, ValueError, IndexError) as exc:
        raise FeedError("malformed OHLC rows") from exc


def parse_kraken_ticker(payload, specs: Iterable[SymbolSpec], now: float) -> dict[str, Quote]:
    """Quotes keyed by our symbol; symbols missing from the response are simply absent."""
    result = _kraken_result(payload)
    quotes = {}
    for spec in specs:
        entry = result.get(spec.kraken_key) or result.get(spec.kraken_pair)
        if not entry:
            continue
        try:
            price = float(entry["c"][0])
            opening = float(entry["o"]) if entry.get("o") else None
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        try:
            bid, ask = float(entry["b"][0]), float(entry["a"][0])
        except (KeyError, TypeError, ValueError, IndexError):
            bid = ask = None
        if bid is not None and not 0 < bid <= ask:
            bid = ask = None
        if price > 0:
            quotes[spec.symbol] = Quote(price=price, open=opening, t=now, bid=bid, ask=ask)
    return quotes


def parse_coinbase_candles(payload) -> list[Candle]:
    """Coinbase rows are [time, low, high, open, close, volume], newest first; return oldest first."""
    if isinstance(payload, dict):
        raise FeedError(str(payload.get("message") or "unexpected response"))
    if not isinstance(payload, list):
        raise FeedError("unexpected response")
    try:
        candles = [Candle(int(r[0]), float(r[3]), float(r[2]), float(r[1]), float(r[4]), float(r[5])) for r in payload]
    except (TypeError, ValueError, IndexError) as exc:
        raise FeedError("malformed candle rows") from exc
    return sorted(candles, key=lambda candle: candle.t)


def parse_binance_klines(payload, seconds: int, now: float) -> list[Candle]:
    """Binance rows are [open time ms, open, high, low, close, volume, close time ms, ...], oldest first.
    Only candles that have closed by ``now`` are kept."""
    if isinstance(payload, dict):
        raise FeedError(str(payload.get("msg") or "unexpected response"))
    if not isinstance(payload, list):
        raise FeedError("unexpected response")
    try:
        candles = [Candle(int(r[0]) // 1000, float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]))
                   for r in payload]
    except (TypeError, ValueError, IndexError) as exc:
        raise FeedError("malformed candle rows") from exc
    return [candle for candle in candles if candle.t + seconds + CLOSE_MARGIN_SECONDS <= now]


def parse_swissquote(payload, now: float) -> Reference:
    """Mid of the first platform's first spread profile; stale when older than one hour."""
    try:
        platform = payload[0]
        profile = platform["spreadProfilePrices"][0]
        mid = (float(profile["bid"]) + float(profile["ask"])) / 2
        quoted_at = float(platform["ts"]) / 1000
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        raise FeedError("unexpected response") from exc
    return Reference(price=mid, t=quoted_at, stale=now - quoted_at > REFERENCE_STALE_SECONDS)


def parse_twelvedata(payload) -> list[Candle]:
    """Twelve Data time_series (requested with timezone=UTC), returned oldest first."""
    if not isinstance(payload, dict):
        raise FeedError("unexpected response")
    if payload.get("status") == "error":
        raise FeedError(str(payload.get("message") or "error"))
    try:
        candles = []
        for row in payload["values"]:
            moment = datetime.strptime(row["datetime"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            candles.append(Candle(int(moment.timestamp()), float(row["open"]), float(row["high"]),
                                  float(row["low"]), float(row["close"]), float(row.get("volume") or 0)))
    except (KeyError, TypeError, ValueError) as exc:
        raise FeedError("malformed values") from exc
    return sorted(candles, key=lambda candle: candle.t)


def closed_candles(candles: list[Candle], now: float) -> list[Candle]:
    """Drop candles whose 15 minutes have not finished yet (with a small margin for clock drift)."""
    return [candle for candle in candles if candle.t + TIMEFRAME + CLOSE_MARGIN_SECONDS <= now]


def check_fresh(candles: list[Candle], now: float) -> list[Candle]:
    """Refuse a candle page whose newest row is more than two candles behind ``now``."""
    if not candles:
        raise FeedError("no candles")
    lag = now - (candles[-1].t + TIMEFRAME)
    if lag > FALLBACK_MAX_LAG_SECONDS:
        raise FeedError(f"stale data (newest candle is {lag / 60:.0f} minutes old)")
    return candles


def quote_from_candles(candles: list[Candle], now: float) -> Quote:
    """Latest close as the price, and the open of the candle about 24 hours back as the open."""
    if not candles:
        raise FeedError("no candles")
    day_ago = [candle for candle in candles if candle.t >= candles[-1].t - DAY + TIMEFRAME]
    return Quote(price=candles[-1].c, open=day_ago[0].o, t=min(now, candles[-1].t + TIMEFRAME))


# ----- live feed -----

class MarketFeed:
    """Live public feeds with per-symbol failure isolation and Coinbase fallback.

    Ticker and candle failures are counted separately: three ticker failures move a symbol's
    price and candles to Coinbase, three candle failures move only its candles there.
    """

    mode = "live"

    def __init__(self, twelve_data_key: str | None = None,
                 fetch_json: Callable[[str], object] = http_get_json,
                 clock: Callable[[], float] = time.time):
        self.twelve_data_key = twelve_data_key
        self._fetch = fetch_json
        self._clock = clock
        self._ticker_failures: dict[str, int] = {}
        self._ohlc_failures: dict[str, int] = {}
        self._on_coinbase: set[str] = set()  # price and candles from Coinbase
        self._candles_on_coinbase: set[str] = set()  # only candles from Coinbase
        self._on_binance: set[str] = set()  # the last price or candles came from Binance (last resort)
        self._twelvedata_cache: tuple[float, list[Candle]] | None = None  # (fetched at, rows)
        self._events: list[tuple[str, str]] = []

    def _uses_twelvedata(self, symbol: str) -> bool:
        return symbol == "GOLD" and bool(self.twelve_data_key)

    def source(self, symbol: str) -> str:
        if self._uses_twelvedata(symbol):
            return "twelvedata"
        if symbol in self._on_binance:
            return "binance"
        on_coinbase = symbol in self._on_coinbase or symbol in self._candles_on_coinbase
        return "coinbase" if on_coinbase else "kraken"

    def display(self, symbol: str) -> str:
        return "Gold (XAU/USD)" if self._uses_twelvedata(symbol) else SYMBOLS[symbol].display

    def drain_events(self) -> list[tuple[str, str]]:
        """Source switches since the last call, as (level, message) pairs."""
        events, self._events = self._events, []
        return events

    def _can_fall_back(self, symbol: str) -> bool:
        return SYMBOLS[symbol].coinbase_product is not None

    def _ticker_ok(self, symbol: str) -> None:
        self._ticker_failures[symbol] = 0
        if symbol in self._on_coinbase:
            self._on_coinbase.discard(symbol)
            self._events.append(("info", f"{symbol} is back on Kraken"))

    def _ticker_failed(self, symbol: str) -> None:
        failures = self._ticker_failures.get(symbol, 0) + 1
        self._ticker_failures[symbol] = failures
        if failures >= KRAKEN_FAILURES_BEFORE_FALLBACK and self._can_fall_back(symbol) \
                and symbol not in self._on_coinbase:
            self._on_coinbase.add(symbol)
            self._events.append(("warning", f"Kraken failed {failures} times in a row for {symbol}; switched to Coinbase"))

    def _ohlc_ok(self, symbol: str) -> None:
        self._ohlc_failures[symbol] = 0
        if symbol in self._candles_on_coinbase:
            self._candles_on_coinbase.discard(symbol)
            self._events.append(("info", f"{symbol} candles are back on Kraken"))

    def _ohlc_failed(self, symbol: str) -> None:
        failures = self._ohlc_failures.get(symbol, 0) + 1
        self._ohlc_failures[symbol] = failures
        if failures >= KRAKEN_FAILURES_BEFORE_FALLBACK and self._can_fall_back(symbol) \
                and symbol not in self._candles_on_coinbase:
            self._candles_on_coinbase.add(symbol)
            self._events.append(("warning", f"Kraken candles failed {failures} times in a row for {symbol}; "
                                            "using Coinbase candles"))

    def _coinbase_candles(self, symbol: str, now: float) -> list[Candle]:
        """Coinbase rows, newest one included (it is still forming); refused when the page is stale."""
        product = SYMBOLS[symbol].coinbase_product
        return check_fresh(parse_coinbase_candles(self._fetch(COINBASE_CANDLES_URL.format(product=product))), now)

    def _binance(self, symbol: str, seconds: int, now: float) -> list[Candle]:
        """Closed Binance candles (the last resort after Kraken and Coinbase). Raises FeedError."""
        pair = SYMBOLS[symbol].binance_pair
        if not pair:
            raise FeedError("not listed")
        url = BINANCE_KLINES_URL.format(pair=pair, interval=BINANCE_INTERVALS[seconds], limit=BINANCE_LIMIT)
        return parse_binance_klines(self._fetch(url), seconds, now)

    def _binance_used(self, symbol: str) -> None:
        if symbol not in self._on_binance:
            self._on_binance.add(symbol)
            self._events.append(("warning", f"Kraken and Coinbase are unreachable for {symbol}; using Binance prices "
                                            "(in USDT, usually within 0.1% of USD)"))

    def _primary_used(self, symbol: str) -> None:
        if symbol in self._on_binance:
            self._on_binance.discard(symbol)
            self._events.append(("info", f"{symbol} is off Binance again"))

    def _twelvedata_rows(self) -> tuple[float, list[Candle]]:
        """(fetched at, rows). Cached for 5 minutes, but never across a 15-minute boundary."""
        now = self._clock()
        cache = self._twelvedata_cache
        if cache and now - cache[0] < TWELVE_DATA_CACHE_SECONDS and cache[0] // TIMEFRAME == now // TIMEFRAME:
            return cache
        key = urllib.parse.quote(self.twelve_data_key or "", safe="")
        self._twelvedata_cache = (now, parse_twelvedata(self._fetch(TWELVE_DATA_URL.format(key=key))))
        return self._twelvedata_cache

    def quotes(self, symbols: Iterable[str]) -> tuple[dict[str, Quote], dict[str, str]]:
        """One Kraken ticker request for all symbols. Returns (quotes, errors by symbol)."""
        now = self._clock()
        symbols = list(symbols)
        quotes: dict[str, Quote] = {}
        errors: dict[str, str] = {}
        kraken_symbols = [s for s in symbols if not self._uses_twelvedata(s)]
        if kraken_symbols:
            specs = [SYMBOLS[s] for s in kraken_symbols]
            try:
                url = KRAKEN_TICKER_URL.format(pairs=",".join(spec.kraken_pair for spec in specs))
                parsed = parse_kraken_ticker(self._fetch(url), specs, now)
                kraken_error = "no price in response"
            except Exception as exc:
                parsed, kraken_error = {}, describe_error(exc)
            for symbol in kraken_symbols:
                if symbol in parsed:
                    quotes[symbol] = parsed[symbol]
                    self._ticker_ok(symbol)
                    self._primary_used(symbol)
                    continue
                self._ticker_failed(symbol)
                errors[symbol] = f"Kraken: {kraken_error}"
                if symbol in self._on_coinbase:
                    try:
                        quotes[symbol] = quote_from_candles(self._coinbase_candles(symbol, now), now)
                        del errors[symbol]
                        self._primary_used(symbol)
                        continue
                    except Exception as exc:
                        errors[symbol] += f"; Coinbase: {describe_error(exc)}"
                try:
                    candles = check_fresh(self._binance(symbol, TIMEFRAME, now), now)
                    quotes[symbol] = quote_from_candles(candles, now)
                    del errors[symbol]
                    self._binance_used(symbol)
                except Exception as exc:
                    errors[symbol] += f"; Binance: {describe_error(exc)}"
        for symbol in symbols:
            if self._uses_twelvedata(symbol):
                try:
                    quotes[symbol] = quote_from_candles(self._twelvedata_rows()[1], now)
                except Exception as exc:
                    errors[symbol] = f"Twelve Data: {describe_error(exc)}"
        return quotes, errors

    def candles(self, symbol: str) -> list[Candle]:
        """Closed 15-minute candles, oldest first. Raises FeedError."""
        now = self._clock()
        try:
            if self._uses_twelvedata(symbol):
                fetched_at, rows = self._twelvedata_rows()
                return closed_candles(rows, fetched_at)  # closed when fetched, not just closed by now
        except Exception as exc:
            raise FeedError(f"Twelve Data: {describe_error(exc)}") from exc
        try:
            if symbol in self._on_coinbase:
                candles = closed_candles(self._coinbase_candles(symbol, now), now)
            else:
                try:
                    candles = parse_kraken_ohlc(self._fetch(KRAKEN_OHLC_URL.format(pair=SYMBOLS[symbol].kraken_pair)))
                except Exception:
                    self._ohlc_failed(symbol)
                    if symbol not in self._candles_on_coinbase:
                        raise
                    candles = closed_candles(self._coinbase_candles(symbol, now), now)
                else:
                    self._ohlc_ok(symbol)
            self._primary_used(symbol)
            return candles
        except Exception as exc:
            primary = f"{SOURCE_LABELS['coinbase' if symbol in self._on_coinbase else 'kraken']}: {describe_error(exc)}"
        try:
            candles = check_fresh(self._binance(symbol, TIMEFRAME, now), now)
        except Exception as exc:
            raise FeedError(f"{primary}; Binance: {describe_error(exc)}") from exc
        self._binance_used(symbol)
        return candles

    def reference(self, symbol: str) -> Reference | None:
        """Swissquote XAU/USD spot for GOLD (comparison only); None for other symbols."""
        if symbol != "GOLD":
            return None
        try:
            return parse_swissquote(self._fetch(SWISSQUOTE_URL), self._clock())
        except Exception as exc:
            raise FeedError(f"Swissquote: {describe_error(exc)}") from exc

    def history(self, symbol: str, seconds: int) -> list[Candle]:
        """Closed candles of ``seconds`` each (1h, 4h or 1d), oldest first, for the long replays.

        Gold always uses Kraken PAX Gold here (Twelve Data's free plan is too small for it).
        Kraken first; Coinbase for 1h and 1d when Kraken fails. Raises FeedError.
        """
        now = self._clock()
        spec = SYMBOLS[symbol]
        try:
            rows = parse_kraken_ohlc(self._fetch(KRAKEN_HISTORY_URL.format(pair=spec.kraken_pair,
                                                                           minutes=seconds // 60)))
            return [candle for candle in rows if candle.t + seconds + CLOSE_MARGIN_SECONDS <= now]
        except Exception as exc:
            kraken_error = describe_error(exc)
        failed = f"Kraken: {kraken_error}"
        if spec.coinbase_product and seconds in COINBASE_GRANULARITIES:
            try:
                url = COINBASE_HISTORY_URL.format(product=spec.coinbase_product, seconds=seconds)
                rows = parse_coinbase_candles(self._fetch(url))
                return [candle for candle in rows if candle.t + seconds + CLOSE_MARGIN_SECONDS <= now]
            except Exception as exc:
                failed += f"; Coinbase: {describe_error(exc)}"
        try:
            return self._binance(symbol, seconds, now)
        except Exception as exc:
            raise FeedError(f"{failed}; Binance: {describe_error(exc)}") from exc


# ----- demo feed -----

DEMO_START_PRICES = {"BTC": 47_000.0, "ETH": 1_560.0, "SOL": 58.0, "GOLD": 3_650.0}
DEMO_ANNUAL_VOLATILITY = {"BTC": 0.55, "ETH": 0.70, "SOL": 0.90, "GOLD": 0.15}
DEMO_EPOCH = 1_577_836_800  # 2020-01-01 00:00 UTC: every demo path starts here
DEMO_HISTORY_BARS = 840  # enough for a full 7-day replay plus its warm-up candles
DEMO_HALF_LIFE_DAYS = 90  # demo prices drift back toward their start level, so they stay realistic
DEMO_DAY_CACHE = 16
DEMO_LONG_BARS = 720  # like Kraken: the newest 720 candles at any interval
DEMO_LONG_SAMPLES = 8  # price samples per long candle (its high and low are the extremes of these)
MINUTES_PER_DAY = DAY // 60
YEAR = 365 * DAY


class _DemoMarket:
    """One symbol's synthetic price path, a pure function of (seed, symbol, time).

    Day-start log prices follow a slowly mean-reverting random walk from DEMO_EPOCH; the minutes of
    each day are a Brownian bridge between two day starts. So a restarted demo shows the price of
    *now*, not a replay of the same path, and two runs agree on any past candle.
    """

    def __init__(self, seed: int, symbol: str):
        self.key = f"{seed}:{symbol}"
        self.home = math.log(DEMO_START_PRICES[symbol])
        volatility = DEMO_ANNUAL_VOLATILITY[symbol]
        self.day_sigma = volatility * math.sqrt(DAY / YEAR)
        self.minute_sigma = volatility * math.sqrt(60 / YEAR)
        self.pull = math.log(2) / DEMO_HALF_LIFE_DAYS
        self.day_starts = [self.home]
        self.day_rng = random.Random(f"{self.key}:days")
        self.days: dict[int, tuple[list[float], list[float]]] = {}

    def _day_start(self, day: int) -> float:
        while len(self.day_starts) <= day:
            level = self.day_starts[-1]
            shock = self.day_rng.gauss(0.0, 1.0)
            self.day_starts.append(level + self.pull * (self.home - level)
                                   - 0.5 * self.day_sigma ** 2 + self.day_sigma * shock)
        return self.day_starts[day]

    def _minutes(self, day: int) -> tuple[list[float], list[float]]:
        """Log price at every minute of ``day`` (both ends included) and per-minute volumes."""
        if day not in self.days:
            rng = random.Random(f"{self.key}:{day}")
            walk = [0.0]
            for _ in range(MINUTES_PER_DAY):
                walk.append(walk[-1] + self.minute_sigma * rng.gauss(0.0, 1.0))
            start, end = self._day_start(day), self._day_start(day + 1)
            pin = end - start - walk[-1]
            levels = [start + step + pin * index / MINUTES_PER_DAY for index, step in enumerate(walk)]
            levels[-1] = end  # exactly the next day's start, so candles join without a rounding seam
            volumes = [rng.uniform(0.5, 5.0) for _ in range(MINUTES_PER_DAY)]
            if len(self.days) >= DEMO_DAY_CACHE:
                del self.days[min(self.days)]
            self.days[day] = (levels, volumes)
        return self.days[day]

    def price_at(self, t: float) -> float:
        day, minute = divmod(int(t - DEMO_EPOCH) // 60, MINUTES_PER_DAY)
        return math.exp(self._minutes(day)[0][minute])

    def candle(self, t: int) -> Candle:
        """The 15-minute bar opening at ``t`` (bars never straddle a UTC day)."""
        day, minute = divmod((t - DEMO_EPOCH) // 60, MINUTES_PER_DAY)
        levels, volumes = self._minutes(day)
        path = [math.exp(level) for level in levels[minute:minute + TIMEFRAME // 60 + 1]]
        volume = round(sum(volumes[minute:minute + TIMEFRAME // 60]), 4)
        return Candle(t, path[0], max(path), min(path), path[-1], volume)


class DemoFeed:
    """Synthetic, seeded prices: the same seed and time always give the same price. No network."""

    mode = "demo"

    def __init__(self, seed: int = 42, clock: Callable[[], float] = time.time):
        self._seed = seed
        self._clock = clock
        self._markets: dict[str, _DemoMarket] = {}
        # The long replays run on their own thread, so they get their own (identical) price paths:
        # a path's caches are not safe to grow from two threads at once. The daily robots read them
        # from the poll thread too, hence the lock.
        self._history_markets: dict[str, _DemoMarket] = {}
        self._history_lock = threading.Lock()

    def _market(self, symbol: str) -> _DemoMarket:
        if symbol not in self._markets:
            self._markets[symbol] = _DemoMarket(self._seed, symbol)
        return self._markets[symbol]

    def source(self, symbol: str) -> str:
        return "demo"

    def display(self, symbol: str) -> str:
        return SYMBOLS[symbol].display

    def drain_events(self) -> list[tuple[str, str]]:
        return []

    def quotes(self, symbols: Iterable[str]) -> tuple[dict[str, Quote], dict[str, str]]:
        now = self._clock()
        quotes = {}
        for symbol in symbols:
            market = self._market(symbol)
            quotes[symbol] = Quote(price=market.price_at(now), open=market.price_at(now - DAY), t=now)
        return quotes, {}

    def candles(self, symbol: str) -> list[Candle]:
        """The last DEMO_HISTORY_BARS closed candles."""
        newest = (int(self._clock()) // TIMEFRAME - 1) * TIMEFRAME
        market = self._market(symbol)
        return [market.candle(newest - back * TIMEFRAME) for back in range(DEMO_HISTORY_BARS - 1, -1, -1)]

    def reference(self, symbol: str) -> Reference | None:
        return None

    def history(self, symbol: str, seconds: int) -> list[Candle]:
        """The last DEMO_LONG_BARS closed candles of ``seconds`` each, sampled from the same path."""
        with self._history_lock:
            return self._sample_history(symbol, seconds)

    def _sample_history(self, symbol: str, seconds: int) -> list[Candle]:
        market = self._history_markets.setdefault(symbol, _DemoMarket(self._seed, symbol))
        newest = (int(self._clock()) // seconds - 1) * seconds
        step = seconds / DEMO_LONG_SAMPLES
        candles = []
        for back in range(DEMO_LONG_BARS - 1, -1, -1):
            t = newest - back * seconds
            if t < DEMO_EPOCH:
                continue
            if seconds % DAY == 0:  # daily bars come straight from the day starts (fast: no minute paths)
                day = (t - DEMO_EPOCH) // DAY
                path = [math.exp(market._day_start(day + i)) for i in range(seconds // DAY + 1)]
            else:
                path = [market.price_at(min(t + i * step, t + seconds - 60)) for i in range(DEMO_LONG_SAMPLES + 1)]
            candles.append(Candle(t, path[0], max(path), min(path), path[-1], 0.0))
        return candles

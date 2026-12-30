"""Shared helpers for the offline tests: fixtures, candle builders and a scriptable fake feed."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hedgefund.market import SYMBOLS, TIMEFRAME, Candle, FeedError, Quote  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
T0 = 1_797_000_000 - 1_797_000_000 % TIMEFRAME  # a 15-minute boundary in December 2026


def load_fixture(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def make_candles(closes, start_t=T0):
    """Candles whose open is the previous close and whose high/low bracket the body."""
    candles, previous = [], closes[0]
    for index, close in enumerate(closes):
        high, low = max(previous, close), min(previous, close)
        candles.append(Candle(start_t + index * TIMEFRAME, previous, high * 1.001, low * 0.999, close, 1.0))
        previous = close
    return candles


class FakeFeed:
    """A feed whose candles, prices and failures are set directly by the test."""

    mode = "live"

    def __init__(self, candles_by_symbol):
        self.candles_by_symbol = {s: list(c) for s, c in candles_by_symbol.items()}
        self.failing: set[str] = set()
        self.candle_calls = 0
        self.quote_age = 0.0  # seconds: how old the quotes are (a stale fallback page)
        self.quote_open: dict[str, float] = {}  # Kraken-style "o" per symbol
        self.reference_errors: dict[str, str] = {}
        self.spread: dict[str, float] = {}  # bid-ask gap in dollars per symbol; none by default

    def add_candle(self, symbol, close):
        last = self.candles_by_symbol[symbol][-1]
        self.candles_by_symbol[symbol].append(
            Candle(last.t + TIMEFRAME, last.c, max(last.c, close), min(last.c, close), close, 1.0))

    def now(self):
        """A moment 30 seconds after the newest candle closed."""
        return max(c[-1].t for c in self.candles_by_symbol.values()) + TIMEFRAME + 30

    def quotes(self, symbols):
        quotes, errors = {}, {}
        for symbol in symbols:
            if symbol in self.failing:
                errors[symbol] = "Kraken: timed out"
            else:
                price, gap = self.candles_by_symbol[symbol][-1].c, self.spread.get(symbol)
                bid, ask = (price - gap / 2, price + gap / 2) if gap is not None else (None, None)
                quotes[symbol] = Quote(price, self.quote_open.get(symbol), self.now() - self.quote_age, bid, ask)
        return quotes, errors

    def candles(self, symbol):
        self.candle_calls += 1
        if symbol in self.failing:
            raise FeedError("Kraken: timed out")
        return list(self.candles_by_symbol[symbol])

    def reference(self, symbol):
        if symbol in self.reference_errors:
            raise FeedError(self.reference_errors[symbol])
        return None

    def source(self, symbol):
        return "kraken"

    def display(self, symbol):
        return SYMBOLS[symbol].display

    def drain_events(self):
        return []

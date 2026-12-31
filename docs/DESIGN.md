# Mini Hedge Fund: design spec

## The problem it solves (say this everywhere, in plain words)

"Would a simple trading strategy actually make money on today's market, and would it beat just
buying and holding?" Most people answer that with a hunch or a YouTube video. Mini Hedge Fund answers it
with real, live prices and fake money: one command, no account, no API key, no install.

Within 10 seconds of `python fund.py` the user sees:
1. A **replay of about 1.5 years** (backtest on real Kraken daily candles): each strategy vs buy-and-hold.
2. A **live paper fund** ($10,000 shared account) that keeps trading forward every minute and
   **survives restarts** (SQLite), so tomorrow they can see whether the replay held up.

Honesty rules: paper money only, never "guaranteed", fees and slippage always applied, a data
outage is shown as an outage (never faked), demo/synthetic data is always labelled DEMO.

## Hard constraints

- Python 3.10+ (CI tests 3.10, 3.11, 3.12, 3.13). **Standard library only**: urllib, json, sqlite3,
  http.server, threading, statistics, argparse, webbrowser. No pip install. No CDN in the page
  (works offline, no tracking).
- Every network call has a timeout (10s) and a User-Agent `mini-hedge-fund/<version>`.
  A hang must never stall the loop.
- Runs on Windows, macOS, Linux. Paths via pathlib. No ANSI colors when stdout is not a TTY or
  `NO_COLOR` is set.
- MIT license, copyright "Naim Katiman".

## Layout

```
fund.py                      # entrypoint: python fund.py [options]
hedgefund/__init__.py        # __version__ = "1.0.0"
hedgefund/config.py          # Config dataclass + argparse + env
hedgefund/market.py          # data sources (Kraken, Coinbase fallback, Swissquote ref, Twelve Data opt, Demo)
hedgefund/strategies.py      # Strategy base, TrendFollowing, MeanReversion, registry
hedgefund/portfolio.py       # Portfolio accounting, sleeves, fees, metrics
hedgefund/backtest.py        # replay strategies over candles -> result dict
hedgefund/robustness.py      # long replays on 1h, 4h and 1d candles, and their honest summary
hedgefund/export.py          # --export DIR: the dashboard as static files (public track record)
hedgefund/sharecard.py       # the long replays as a 1200x630 SVG (dashboard download, --export, --card)
hedgefund/lab.py             # the strategy lab: a daily robot with other settings beside its usual ones (/api/lab)
hedgefund/trial.py           # --try: the lab from the command line, one answer and exit; tries.json counts tries across runs
hedgefund/doctor.py          # --doctor: plain-words check-up of Python, folder, port, clock and price sources
hedgefund/ledger.py          # ledger.jsonl: one fingerprinted line per day; --verify names the first changed day
hedgefund/hunt.py            # --hunt: proposer, tester, judge and paper trading for new rules; --approve
hedgefund/luck.py            # the luck figure (block bootstrap) and best_of for many tries
hedgefund/notify.py          # optional trade alerts: Telegram bot or chat webhook, off the poll thread
hedgefund/store.py           # SQLite persistence
hedgefund/engine.py          # Engine: loop thread, snapshot, pub/sub, reset
hedgefund/server.py          # ThreadingHTTPServer: dashboard + JSON + SSE
hedgefund/static/            # the dashboard: index.html, app.css, ES modules (no library), Barlow fonts
tests/test_*.py              # unittest, offline only (fixtures, no network)
.github/workflows/ci.yml
README.md, LICENSE, pyproject.toml, .gitignore, docs/DESIGN.md
```

## CLI (fund.py)

```
python fund.py                 # live, opens browser at http://127.0.0.1:8765
  --port 8765  --host 127.0.0.1
  --interval 60                # seconds between polls (min 15)
  --symbols BTC,ETH,SOL,GOLD   # default all four
  --capital 10000              # only used when creating a new fund
  --reset                      # wipe the saved fund and start fresh (asks y/N on a TTY unless --yes)
  --demo                       # synthetic prices, no network, labelled DEMO everywhere
  --no-browser
  --data-dir PATH              # default: ./data, or ./data/demo with --demo  (created if missing)
  --once                       # one poll + print summary + exit (good for cron and CI smoke)
```
Env overrides: `MHF_PORT`, `MHF_INTERVAL`, `MHF_SYMBOLS`, `MHF_DATA_DIR`, `TWELVE_DATA_API_KEY`.
One process per data dir: an OS lock on `<data-dir>/fund.lock` (msvcrt/fcntl) makes a second
instance, `--once` or `--reset` exit with "This fund is already running". The saved fund records its
mode; resuming a demo fund live (or the reverse) is refused. Demo candles are never cached.
If the port is busy, try the next 10 ports and print the one used. Ctrl+C shuts down cleanly
(saves state, prints final summary). Startup banner prints the dashboard URL, mode, symbols,
data dir, and whether the fund was resumed ("Resumed fund from 2026-12-18, equity $10,231.40")
or created.

Terminal tick line (one per poll):
`12:01:00  equity $10,231.40 (+2.31%)  BTC 47,215  ETH 1,562  SOL 57.9  GOLD 3,658  | 1 trade: trend BUY 0.021 BTC @ 47,215`

## Symbols and data (market.py)

| key  | display    | primary source (candles + last price)          | notes |
|------|------------|------------------------------------------------|-------|
| BTC  | BTC/USD    | Kraken `XBTUSD`                                | fallback Coinbase `BTC-USD` |
| ETH  | ETH/USD    | Kraken `ETHUSD`                                | fallback Coinbase `ETH-USD` |
| SOL  | SOL/USD    | Kraken `SOLUSD`                                | fallback Coinbase `SOL-USD` |
| GOLD | Gold (PAXG)| Kraken `PAXGUSD` (PAX Gold, 1 token = 1 troy oz, trades 24/7, has history) | Swissquote XAU/USD spot shown as a reference price + basis; if `TWELVE_DATA_API_KEY` is set, XAU/USD prices and 15-minute candles from Twelve Data replace PAXG; daily candles stay PAXG |

Endpoints (all keyless, verified live 2026-12-20):
- Kraken OHLC: `https://api.kraken.com/0/public/OHLC?pair=XBTUSD&interval=15` -> `{"error":[],"result":{"<KEY>":[[time,open,high,low,close,vwap,volume,count],...],"last":N}}`.
  The result key is NOT the request pair (XBTUSD -> XXBTZUSD); take the single key that is not
  `"last"`. Values are strings. The LAST row is the still-forming candle: never feed it to signals.
  Returns up to 720 rows.
- Kraken Ticker: `https://api.kraken.com/0/public/Ticker?pair=XBTUSD,ETHUSD,SOLUSD,PAXGUSD` ->
  `result[KEY].c[0]` last price, `.o` today's open (use for 24h-ish change), keys renamed as above;
  map back by trying both the requested altname and the renamed key, or request per pair.
  A non-empty `error` array is a failure.
- Coinbase candles fallback: `https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=900`
  -> `[[time, low, high, open, close, volume], ...]` NEWEST FIRST (note column order differs).
- Swissquote reference: `https://forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/XAU/USD`
  -> array of platforms, each with `spreadProfilePrices[]` (`bid`,`ask`) and `ts` (epoch ms).
  Reference = mid of the first platform's first profile. If `ts` is older than 1 hour, mark
  `stale: true` ("market closed", normal on weekends). It is a reference only, never traded.
- Twelve Data (optional): `https://api.twelvedata.com/time_series?symbol=XAU/USD&interval=15min&outputsize=700&apikey=KEY`.

Candle model: `Candle(t:int epoch sec, o,h,l,c: float, v: float)`. Timeframe 15 minutes.
Each poll: fetch ticker (1 request for all Kraken symbols) every interval; refresh OHLC per symbol
only when a new 15-minute boundary has passed (or at startup). Per-source failure is isolated:
one symbol failing does not stop the others. After 3 consecutive Kraken failures for a symbol,
try Coinbase for that symbol; show the active source per market in the UI.

DemoFeed: seeded random walk per symbol from realistic start prices, anchored to a fixed epoch
(2020-01-01) so the price at time T depends only on (seed, symbol, T): a restarted demo shows
today's price, not a replay. Day starts drift slowly back to the start level; minutes are a
Brownian bridge between them. Deterministic with `--demo` (seed 42), no network.

Freshness: Coinbase pages whose newest candle is over 30 minutes old are refused ("stale data");
the engine never marks or trades a quote older than 30 minutes and counts that symbol as impaired.
A candle is closed 15 s after its end (clock drift). Twelve Data's cache never crosses a 15-minute
boundary. Ticker and OHLC failures are counted separately (3 OHLC failures move only candles).

## Strategies (strategies.py)

Base class, deliberately tiny so users can add their own (README shows a 15-line example):

```python
class Strategy:
    id: str; name: str; description: str   # description = one plain-English sentence
    warmup: int                              # closed candles needed
    timeframe: int                           # seconds per candle: 900 (default) or 86400
    def size(self, candles) -> float: ...    # share of the slot to invest, 0 to 1 (default 1)
    params: dict
    def signal(self, candles: list[Candle], in_position: bool) -> Signal | None: ...
# Signal(action="buy"|"sell", reason="EMA 20 crossed above EMA 50 (47,210 > 47,180)")
```
Signals are evaluated only on CLOSED candles, once per new closed candle per symbol (no repaint,
no double trades within a candle). Up to 4 unseen closed candles are evaluated in order (filled at
the current price); more than that are skipped with a warning event. Long or flat only (no shorting, no leverage): say so in README.

Daily strategies (`timeframe = 86400`) use `feed.history(symbol, 86400)`, fetched once per new day and
retried every 5 minutes while the new candle is missing. No daily candles means no trades and a `degraded`
status. On a new fund, or with more than one unseen day, `catch_up` moves each slot to the position the rule
would hold now. How the rules were picked: `docs/RESEARCH.md`.

1. **DailyTrend** (`trend1d`): the TrendFollowing rule on daily candles, sized by volatility.
2. **DailyBreakout** (`breakout1d`): buy above the highest of the previous 55 closes, sell below the lowest
   of the previous 20, sized by volatility.
   Size = min(1, 40% / yearly volatility of the last 30 closes), set at entry and not rebalanced.
3. **TrendFollowing** (`trend`, classic): EMA fast 20, slow 50 on closes. Buy when fast crosses above slow
   and not in position; sell when fast is below slow and in position. Optional ATR(14)
   trailing stop at 3x ATR from the highest close since entry (sell, reason "trailing stop").
4. **MeanReversion** (`meanrev`, classic): 20-bar SMA and stdev, z = (close - sma)/stdev. Buy when z < -2 and
   not in position; sell when z >= 0 (reverted to mean) or z > +2; stop-loss at -4% from entry.
   Guard stdev == 0.
5. **Buy & Hold** benchmark (not a strategy sleeve): equal-weight buy of every symbol at fund
   inception price; shown as a line on the equity chart and as "vs benchmark" numbers.

Registry: `STRATEGIES = [DailyTrend(), DailyBreakout()]` for new funds; adding a class to the list is the only
step to add a strategy. `CLASSIC = [TrendFollowing(), MeanReversion()]` is only for funds saved with them.

## Portfolio accounting (portfolio.py)

- One shared cash account (default $10,000). Capital is split into **sleeves**: each strategy gets
  an equal allocation (capital / n_strategies) and inside a sleeve each symbol gets an equal slot
  (allocation / n_symbols). A buy uses the slot's available value: `notional = min(slot_value, sleeve cash)`
  where slot_value starts at the slot's allocation and compounds with that slot's realized P&L.
  Never spend cash that is not there; never go negative cash.
- Fees: 0.26% of notional per fill (Kraken taker). Slippage: 5 bps against you (buy at
  price*(1+0.0005), sell at price*(1-0.0005)). Both configurable, both recorded on each trade.
- Measured spread: every Kraken ticker check also records half the best bid-ask gap as a percent of
  the mid (`hedgefund/spread.py`, the newest 500 checks per market, saved with the fund and kept on
  reset). The median of the widest market is set against the slippage charged: "covered" when it is
  at or below the charge, "higher" when the charge is too kind, "too_early" while any measured
  market has under 3 checks. It is the quoted top-of-book gap at check times, not depth. Feeds
  without a bid and ask (demo, fallbacks) and stale quotes record nothing.
- Position per (strategy, symbol): qty, avg_entry, opened_at, high_since_entry.
- Realized P&L on sell = (fill - avg_entry) * qty - sell fee - buy fee attributed to that qty.
  Win = realized P&L > 0. Per-strategy: trades, closed trades, wins, realized, unrealized, fees.
- Equity = cash + sum(qty * last price). Invariant (tested): equity == starting_capital +
  realized + unrealized - fees not yet attributed (i.e. total accounting closes to the cent).
- Metrics: total return %, max drawdown % (peak to trough on equity snapshots, starting from the starting capital), Sharpe (annualized
  from duration-weighted per-snapshot returns, leaving out restart gaps, `null` until >= 30 snapshots, guard zero variance), win rate (`null`
  when no closed trades), exposure % (gross market value / equity).
- Use float with rounding at display only; tests use assertAlmostEqual.

## Backtest (backtest.py)

The first replayed bar keeps 3x the longest strategy warm-up (153 candles) as history, so a fresh
fund with 719 Kraken candles replays about 6 days; the verdict states the real span.
`run_backtest(candles_by_symbol, strategies, capital, fee, slippage) -> dict` replays the same
Portfolio + strategies bar by bar over the closed candles (all daily candles, or ~7 days of 15m bars),
returning the same per-strategy numbers + equity curve + trades + buy-and-hold return. Must use
exactly the same code path as live trading (no second implementation). Re-run on startup and when
new candles arrive (at most once per 15 minutes). This is what makes the app useful in the first
10 seconds.

## Persistence (store.py)

SQLite at `<data-dir>/fund.db`. Tables: `meta(key,value)` (version, inception, starting_capital,
benchmark entry prices, symbols), `positions`, `trades`, `snapshots(t, equity, benchmark)`,
`events`, `candles(symbol, t, o,h,l,c,v)` (so gold/fallback history accumulates across restarts),
`strategy_state(strategy, symbol, last_candle_t, high_since_entry)` (so a restart never re-trades a
candle already handled). Writes per tick are one transaction. Schema version in meta; `--reset`
deletes the file. Snapshots: one per poll, but keep at most 1 per 5 minutes after 7 days.

## Engine (engine.py)

`Engine(config, feed, store)`; `start()` runs a daemon thread; `stop()`; `snapshot() -> dict` (the
API state below, built under a lock, returns a deep copy); `subscribe() -> queue.Queue`,
`unsubscribe(q)`: every tick pushes the new snapshot to subscriber queues (drop oldest if full,
maxsize 5); `reset()` wipes and restarts the fund in place; `tick()` one poll, usable from tests
and `--once`. Status: `starting` -> `running`; `degraded` when some symbols fail; `error` when all
fail (with message and retry countdown; exponential backoff to max 5 minutes, then normal).

## HTTP API (server.py): the contract the dashboard is built against

Bind 127.0.0.1 by default. `serve(engine, host, port) -> ThreadingHTTPServer`.
- `GET /` -> index.html. `GET /api/state` -> state JSON. `GET /healthz` -> `{"ok":true}`.
- `GET /api/stream` -> `text/event-stream`; sends `event: state\ndata: <json>\n\n` immediately and
  on every tick; `: ping` comment every 15 s; client disconnect must not crash the server.
- `POST /api/reset` -> requires header `X-MHF-Action: reset` and a same-origin `Origin`/`Host`
  (blocks cross-site requests to localhost); returns new state.
- `GET /api/export.csv` -> trades CSV download.
- Security headers on HTML: `Content-Security-Policy: default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'`,
  `X-Content-Type-Options: nosniff`. Never serve files outside static/. Quiet access log.

State JSON (all times ISO 8601 UTC with `Z`, money as floats, nulls allowed where noted):
```json
{
  "version": "1.0.0",
  "mode": "live",                       // "live" | "demo"
  "status": {"state": "running", "message": "All markets live", "last_update": "...",
             "last_good_update": "...",   // last poll with a fresh price; null before the first one
             "next_update": "...", "poll_seconds": 60, "consecutive_failures": 0},
  "account": {"starting_capital": 10000, "equity": 10231.4, "cash": 6120.0, "exposure_pct": 40.2,
              "pnl": 231.4, "return_pct": 2.31, "fees_paid": 12.4, "max_drawdown_pct": -1.2,
              "sharpe": null, "inception": "...", "benchmark_return_pct": 1.1,
              "day_change_pct": 0.4,         // vs 24h ago (vs starting capital while younger; null after a gap)
              "slippage_paid": 3.1,
              "split": {"price_moves": 246.9, "fees": -12.4, "slippage": -3.1},  // where the pnl came from; the three add up to it
              "spread": {"charged_pct": 0.05, "verdict": "covered", "worst": "SOL", "min_checks": 3, "keep": 500,  // null without bid/ask data
                         "markets": [{"symbol": "SOL", "checks": 120, "median_pct": 0.0083, "high_pct": 0.012}]}},
  "strategies": [{"id": "trend", "name": "Trend Following",
                  "description": "Buys when the short-term average climbs above the long-term average, sells when it drops back.",
                  "allocation": 5000, "equity": 5150.2, "pnl": 150.2, "return_pct": 3.0,
                  "trades": 6, "closed_trades": 3, "win_rate": 66.7, "exposure_pct": 50.0,
                  "timeframe": 86400, "params": {"fast": 20, "slow": 50},
                  // the live record against the replay's range over the same time (about 19 in 20);
                  // verdict too_early | as_expected | worse | better; null without a replay
                  "vs_replay": {"verdict": "as_expected", "expected_pct": 0.4, "low_pct": -3.1, "high_pct": 4.0}}],
  "markets": [{"symbol": "BTC", "display": "BTC/USD", "source": "kraken", "price": 47215.0,
               "change_24h_pct": 1.2, "updated": "...", "stale": false, "warming_up": null,
               "sparkline": [ /* last 96 closes */ ],
               "indicators": {"ema_fast": 47210.0, "ema_slow": 47180.0, "zscore": -0.4},
               "reference": null}],      // GOLD: {"source":"swissquote","label":"XAU/USD spot","price":3657.8,"basis_pct":0.1,"stale":true,"updated":"...","error":null}
                                         // stale = quote over 1h old (market closed); error = fetch failed (outage)
                                         // change_24h_pct is from the candle open 24h back (Kraken "o" only without history)
  "positions": [{"strategy": "trend", "symbol": "BTC", "qty": 0.021, "avg_price": 47100.0,
                 "price": 47215.0, "market_value": 991.5, "unrealized_pnl": 2.4,
                 "unrealized_pct": 0.24, "opened": "..."}],
  "trades": [{"id": 12, "time": "...", "strategy": "trend", "symbol": "BTC", "side": "buy",
              "qty": 0.021, "price": 47238.6, "fee": 2.58, "notional": 991.9,
              "realized_pnl": null, "reason": "EMA 20 crossed above EMA 50"}],   // newest first, max 100
  "equity_curve": [{"t": "...", "equity": 10000.0, "benchmark": 10000.0}],      // <= 500 points
  "backtest": {"from": "...", "to": "...", "bars": 672, "timeframe": "15m",
               "account": {"return_pct": 1.8, "max_drawdown_pct": -2.1, "trades": 14,
                           "split": {"price_moves": 221.0, "fees": -36.4, "slippage": -4.6}},
               "benchmark_return_pct": -0.6, "benchmark_max_drawdown_pct": -4.0,
               "strategies": [{"id": "trend", "return_pct": 2.5, "trades": 8, "win_rate": 50.0, "max_drawdown_pct": -1.9,
                               "split": {"price_moves": 148.2, "fees": -20.8, "slippage": -2.4},
                               "bar_drift": [0.00012, 0.0041]}],   // mean and spread of the log return per bar
               "equity_curve": [{"t": "...", "equity": 10000.0, "benchmark": 10000.0}],
               "verdict": "Over the last 7 days the fund returned +1.80% vs buy-and-hold -0.60%."},  // null until computed
  "robustness": {                                 // the long replays ("Does it hold up?")
    "computed_at": "...",                          // null (and pending: true) until the long replays finish
    "pending": false,
    "periods": [{"timeframe": "1d", "span": "1.5 years", "days": 567.0, "from": "...", "to": "...", "bars": 567,
                 "fund_return_pct": 4.2, "fund_max_drawdown_pct": -9.8, "benchmark_return_pct": -14.2,
                 "strategies": [{"id": "trend", "name": "Trend Following", "return_pct": -9.0, "trades": 56,
                                 "win_rate": 41.0, "max_drawdown_pct": -18.0, "beat_hold": true}],
                 "curve": [{"equity": 10000.0, "benchmark": 10000.0}],   // <= 60 points
                 "missing": {"GOLD": "Kraken: can't connect"}}],      // only when a market had no candles
                 // first the 15m replay, then 1h, 4h and 1d
    "errors": {"4h": "BTC: Kraken: can't connect"},  // timeframes that could not be replayed at all
    "strategies": [{"id": "trend", "name": "Trend Following", "beat": 2, "of": 4, "edge_points": 1.6}],
    "verdict": "Trend Following beat buy-and-hold in 3 of 4 periods, up to 1.5 years."
  },
  "events": [{"time": "...", "level": "info", "message": "Trend Following bought 0.021 BTC: EMA 20 crossed above EMA 50"}]
}
```

## Long replays (robustness.py)

The same strategies also run on Kraken 15-minute, 1-hour, 4-hour and daily candles (the newest 720 at each interval, Kraken's limit; Coinbase is the fallback for 1h and 1d,
it has no 4h). After the usual 3x warm-up that is about 3 weeks, 3 months and 1.5 years. Same
`run_backtest`, fees and slippage; strategy parameters stay in candles (EMA 20/50 on daily candles is
the classic daily crossover). Gold uses Kraken PAX Gold here even with a Twelve Data key. The engine
runs them on their own thread at start and every 6 hours (10 minutes after a failure), never on
the poll thread and never on the paper fund. `--long-replay` prints the same table and exits.
A strategy "beats" buy-and-hold in a period when its sleeve's return is higher than buy-and-hold's.

## Dashboard (static/): a fund fact sheet

`index.html`, `app.css`, `app.js`, `chart.js` (the main chart) and `surface.js` (the map of any two dates), plain
ES modules, no library, no build step, no external request. Text is set in Barlow from `static/fonts/`
(SIL Open Font License, `OFL.txt` beside it). Deep teal on white; green and red mean gain and loss and
nothing else, always with a sign or an arrow. Light and dark follow the system, and a button overrides.
Connects to `/api/stream` (EventSource) and falls back to polling `/api/state` every 10 s; says it is
reconnecting if the stream drops.

Top to bottom:
1. **Header band**: name, links to each section, one status word (Live, Starting, Demo, degraded, error,
   reconnecting), "Paper money", theme button. On phones the links are a bar at the bottom.
2. **A switch**: the replay and the live paper fund are different results, so everything under the switch shows one
   of them. Until the live fund is a month old (a day for 15-minute robots) the page opens on the replay, and
   the live fund says "too early to tell" (early on the gap is mostly buy-and-hold's entry fees).
3. **Answer**: the fund's value divided by buy-and-hold's, minus one, as one number, with a sentence that says so
   ("The fund ended with 20.07% less money than holding"). Beside it: end value, return and worst fall of both.
4. **Chart**: return since the start, fund against buy-and-hold, zero line, the gap tinted ("Fund ahead", "Fund
   behind") and labelled in dollars. Point, drag or use the arrow keys to read a day; "Play from the start"
   draws it over time. "Against hold" picks the whole fund or one robot. On a phone the names and the gap are a
   key above the plot, so no words cover a line. The period and its terms are said once, under the chart.
5. **Any two dates** (one step away): a flat map, first date across and second date up, coloured and signed by
   whether the fund ended ahead of or behind holding between them. Dragging or "Tilt to 3D" turns the same
   figures into heights over a sheet at zero. Two sliders and a table give them without the picture.
6. **Strategies** (result, trades, closed-trade bars, Details) and **periods** (the long replays, saved as a picture).
   Under the periods, folded away, **Try your own settings** (the lab): the settings on the left; on the right the
   verdict, the count of tries with its luck figure, and yours, the usual settings and holding on one scale. Hidden on
   a published record, which has no running fund to ask. `--try` runs the same lab from the command line, and both
   write the count to `tries.json` in the data folder: every try of a robot, on any markets, while its newest
   daily candle is within 90 days of today's, so tries in separate runs (an AI agent looping through settings,
   say), across midnight or on fewer markets are counted together. A lock file keeps two writers apart.
7. **Live paper fund**: its own tinted band, leading with what can be concluded yet, then value, return and costs.
8. **What the robots are waiting for**: each paper robot's own rule, closest first, with its level drawn from the
   price now (above it to the right, below it to the left). It follows the live fund because it is about the live
   robots, not the replay.
9. **Trades** (a timeline per market with one named lane per robot, or the log with reasons and CSV), **markets**
   (robots' result, price, 24 hours, and the quote status: once when all agree, else per market) and the footer with "Reset" (on a published record, the day-by-day record and how to check it).

Choices of what is shown are tinted when chosen; actions are outlined buttons.

A quote says which of these it is: live, demo, "Stale" (market closed or an old quote), "Fetch failed" (the
request failed) or waiting for its first price. Empty states say what happens next. Tabular figures,
keyboard reachable, 44 px touch targets, works at 360 px wide, reduced motion respected.

## Tests (unittest, offline)

`python -m unittest discover -s tests -v` must pass. Cover: Kraken OHLC/ticker parsing incl.
renamed keys and dropped forming candle; Coinbase column order + newest-first; Swissquote parse
and staleness; EMA/SMA/z-score math; trend crossover buy/sell; mean reversion entry/exit/stop;
no double trade within one candle; portfolio fees/slippage/realized P&L/cash never negative;
accounting invariant; max drawdown & Sharpe guards; backtest uses the live Portfolio and is
deterministic on fixtures; store round-trip + resume does not re-trade the last candle; engine
tick with a fake feed (one symbol failing -> degraded, all failing -> error); server endpoints
(state schema keys, SSE first event, reset blocked without header/with foreign Origin, path
traversal blocked) on an ephemeral port.

# Mini Hedge Fund

[![CI](https://github.com/naimkatiman/mini-hedge-fund/actions/workflows/ci.yml/badge.svg)](https://github.com/naimkatiman/mini-hedge-fund/actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776ab)
![No API keys](https://img.shields.io/badge/API%20keys-none-2ea44f)
![Dependencies](https://img.shields.io/badge/dependencies-0-2ea44f)
[![MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

[Mini Hedge Fund in 30 seconds](https://naimkatiman.github.io/trading/mini-hedge-fund/)

**Would a simple trading strategy actually make money on today's market, and would it beat just
buying and holding?** Mini Hedge Fund answers that with real, live prices and fake money: one
command, no account, no API key, nothing to install.

```
python fund.py
```

![Two simple robots against buy-and-hold over 6 days, 3 weeks, 3 months and 1.5 years](docs/long-replay.svg)

<sub>The long replay on real Kraken prices, 21 Dec 2026: `python fund.py --long-replay`. Over
1.5 years the trend follower made +1.2% while buying and holding lost 38.2%. Over the last 6 days
it lost. That is the point: one short test tells you almost nothing.</sub>

- **An honest answer in 10 seconds.** A 7-day replay straight away, then the same rules on hourly,
  4-hour and daily candles, up to 1.5 years, each against buy-and-hold.
- **Then a live forward test.** A $10,000 paper fund keeps trading on prices it has never seen,
  and survives restarts. That is the real test of any backtest.
- **Fees and slippage are always charged**, and a feed outage is shown as an outage, never
  papered over with made-up prices.
- **Paper money only.** It never connects to a broker or exchange account.
- **Optional extras:** trade alerts on Telegram, Discord or Slack, a picture of the result to
  share, and a public track record on GitHub Pages that updates itself.

![Mini Hedge Fund dashboard](docs/screenshot.png)

## Quick start (30 seconds)

You need Python 3.10 or newer ([python.org/downloads](https://www.python.org/downloads/)).
Nothing else.

1. Get the code: click **Code > Download ZIP** on GitHub and unzip it, or
   ```
   git clone https://github.com/naimkatiman/mini-hedge-fund
   cd mini-hedge-fund
   ```
2. Open a terminal **inside that folder** (the one that contains `fund.py`):
   - **Windows:** open the folder in File Explorer, click the address bar, type `cmd` and press
     Enter.
   - **macOS:** right-click the folder in Finder and choose **New Terminal at Folder**.
   - **Linux:** right-click inside the folder and choose **Open in Terminal**.
3. Start it by typing the command for your computer and pressing Enter:

   | Your computer | Command to type |
   |---------------|-----------------|
   | Windows       | `py fund.py` |
   | macOS / Linux | `python3 fund.py` |

4. Your browser opens the dashboard at <http://127.0.0.1:8765> (if it does not, copy that address
   into your browser). Press **Ctrl+C** in the terminal to stop; the fund is saved.

The rest of this page writes `python fund.py`; type `py` (Windows) or `python3` (macOS / Linux)
instead of `python` if that is what worked for you in step 3.

No internet? Run `python fund.py --demo` to try it on made-up prices (clearly labelled **DEMO**).
The demo keeps its own fund in `data/demo`, so it never touches your real one.

## What you will see

Within about 10 seconds:

1. **The answer, in one sentence.** On the first day it is the replay's answer; after a day of
   live trading it becomes the live one, for example "Your strategies are **beating** buy-and-hold
   by 1.2 points since Dec 18." (Earlier than that, the live gap mostly reflects the entry fees
   buy-and-hold pays on everything at once, so it is shown as "too early to tell".)
2. **A 7-day replay.** Both strategies are run over the last 7 days of real 15-minute prices, and
   compared with simply buying and holding. This gives you a result straight away instead of
   waiting days. On the very first run it covers about 6 days, because the first candles are used
   to warm up the averages; it grows to 7 days as the saved candle history builds up.
3. **A live paper fund** with $10,000 that keeps trading forward, checking prices every minute.
   This is the honest test: does the replay hold up on prices it has never seen?
4. **Strategy cards** with profit or loss, win rate, number of trades, and the replay result beside
   the live result.
5. **Market cards** for BTC, ETH, SOL and GOLD: price, change over the last 24 hours (measured
   from the candle 24 hours back, the same way for every source), a small chart, and what each
   strategy currently sees ("Trend: up", "z-score -0.4: near average").
6. **Open positions, a trade list** with the reason for every trade (download as CSV), and an
   activity feed.

The terminal also prints one line per price check:

```
12:01:00  equity $10,231.40 (+2.31%)  BTC 47,215  ETH 1,562  SOL 57.9  GOLD 3,658  | 1 trade: trend BUY 0.021 BTC @ 47,215
```

## Does it hold up? (long replays)

Seven days can be luck. So the dashboard also replays both strategies on longer candles: about
**3 weeks of hourly candles, 3 months of 4-hour candles and 1.5 years of daily candles**, with the
same code, fees and slippage. The **Does it hold up?** table shows each strategy against
buy-and-hold in every period, and says plainly when neither beats it. A strategy that wins on one
candle size and loses on the rest is probably luck.

You can also get the table straight in the terminal, without starting a fund:

```
python fund.py --long-replay
```

```
Candles  Period     Buy & hold  Trend Following          Mean Reversion
-------  ---------  ----------  -----------------------  -------------------------
15m      7 days     +1.31%      -3.24% lost (45 trades)  -5.97% lost (101 trades)
1h       3 weeks    +0.83%      -5.77% lost (52 trades)  -6.26% lost (84 trades)
4h       3 months   +4.22%      -0.18% lost (51 trades)  +2.36% lost (96 trades)
1d       1.5 years  -14.25%     -8.95% beat (57 trades)  +19.35% beat (115 trades)
```

Add `--card result.svg` to also save the result as a 1200 x 630 picture, sized for link previews
and posts. On the dashboard, **Save as picture** under the table does the same as a PNG.

(That example is `--long-replay --demo`, on made-up prices. Run it without `--demo` for today's
real answer.) The long replays use Kraken's newest 720 candles at each size, with Coinbase as the
backup for hourly and daily candles. They are refreshed every 6 hours and never touch your paper
fund.

## Trade alerts on your phone (optional)

Get a message every time the paper fund trades, with the reason and where the fund stands
against buy-and-hold:

```
Trend Following bought 0.021 BTC at $47,215.00.
Why: EMA 20 crossed above EMA 50.
Paper fund: $10,231.40 (+2.31%), +1.20 points against buy-and-hold.
```

**Telegram** (free): message [@BotFather](https://t.me/BotFather), send `/newbot` and copy the
token it gives you. Send your new bot any message, then open
`https://api.telegram.org/bot<token>/getUpdates` in a browser and copy the `"chat":{"id":...}`
number. Then, before starting the fund:

| Your computer | Commands |
|---------------|----------|
| Windows (cmd) | `set MHF_TELEGRAM_TOKEN=<token>` and `set MHF_TELEGRAM_CHAT_ID=<id>` |
| macOS / Linux | `export MHF_TELEGRAM_TOKEN=<token> MHF_TELEGRAM_CHAT_ID=<id>` |

**Discord, Slack and others**: set `MHF_WEBHOOK_URL` to the channel's incoming webhook address.

Run `python fund.py --notify-test` to check that a test message arrives. You also get one message
if prices stop for five checks in a row, and one when they come back. Your token is never printed
or saved, and a chat service that is down never delays the fund.

## Publish a public track record (optional)

Anyone can claim a strategy works. A paper fund that has traded in public, every hour, for months,
with every trade listed, is harder to argue with. `--export` makes one:

```
python fund.py --export site
```

That does one price check and writes the dashboard into the `site` folder as plain files
(`index.html`, `state.json`, `trades.csv`, a `badge.svg` for your README, `share-card.svg` and `summary.json`).
Any static host can serve it, and nothing on the published page can change the fund.

To have GitHub run it for you every 30 minutes, for free, on your fork:

1. **Settings > Pages > Source**: choose **GitHub Actions**.
2. **Settings > Secrets and variables > Actions > Variables**: add `TRACK_RECORD` with the value `on`.
3. **Actions > Public track record > Run workflow** to start it now.

The fund is saved on a branch called `track-record-data` (replaced on every run, so it stays
small). The page says plainly that it is a published paper fund. For trade alerts from it, add
`MHF_TELEGRAM_TOKEN` and `MHF_TELEGRAM_CHAT_ID` (or `MHF_WEBHOOK_URL`) as repository **secrets**.

## How the two strategies work

The $10,000 is split equally between the strategies, and each strategy splits its share equally
across the four markets. Each strategy only looks at **finished** 15-minute candles, so it trades
at most once per market every 15 minutes.

**Trend Following** ("ride the wave")
Buys when the short-term average price (last 20 candles) climbs above the long-term average (last
50 candles), and sells when it drops back below. The dashboard calls these averages **EMA 20** and
**EMA 50** (exponential moving averages, which give recent candles more weight). A trailing stop,
on by default, also sells if the price falls a long way (3x its typical 15-minute range, the
"ATR") from its best level since the buy; set `atr_stop` to 0 in `hedgefund/strategies.py` to
turn it off.

**Mean Reversion** ("buy the dip, sell the bounce")
Measures how far the price is from its recent 20-candle average. That distance is the
**z-score**: 0 means right at the average, -2 means 2 standard deviations below it. When the
price is unusually low (a z-score below -2), it buys. It sells when the price gets back to
average, or if the price falls 4% below where it bought (stop-loss).

**Buy & Hold** is the yardstick, not a strategy: it puts equal money into every market on day one
and never touches it. If the strategies cannot beat this, they are not adding value.

## Data sources

All feeds are public and need no key or account.

| Market | Where the price comes from | Backup | Notes |
|--------|----------------------------|--------|-------|
| BTC/USD | Kraken | Coinbase | Coinbase is used after 3 Kraken failures in a row (prices and candles are counted separately) |
| ETH/USD | Kraken | Coinbase | |
| SOL/USD | Kraken | Coinbase | |
| Gold (PAXG) | Kraken PAX Gold | none | Swissquote XAU/USD spot shown beside it as a reference only ("market closed" at weekends, "unavailable" if the feed fails) |
| Gold (XAU/USD), optional | Twelve Data | none | Only if you set `TWELVE_DATA_API_KEY` (free key); replaces PAXG |

Each card on the dashboard shows which source is active. If a feed is down, the dashboard says so;
prices are never invented. A price more than 30 minutes old (for example a cached Coinbase page)
is shown as stale and is never traded on.

## Options

| Option | Default | What it does |
|--------|---------|--------------|
| `--port` | `8765` | Dashboard port. If busy, the next free port (up to 10 more) is used and printed. |
| `--host` | `127.0.0.1` | Address to listen on. The default keeps it private to your computer; any other address lets everyone on your network see the dashboard and press Reset, with no password. |
| `--interval` | `60` | Seconds between price checks (minimum 15). |
| `--symbols` | `BTC,ETH,SOL,GOLD` | Which markets to trade. |
| `--capital` | `10000` | Starting money. Only used when a new fund is created. |
| `--reset` | off | Wipe the saved fund and start fresh (asks y/N unless `--yes`). |
| `--yes` | off | Skip the `--reset` confirmation. |
| `--demo` | off | Made-up prices, no internet, labelled DEMO everywhere. |
| `--no-browser` | off | Do not open the browser automatically. |
| `--data-dir` | `./data` (`./data/demo` with `--demo`) | Folder where the fund is saved. |
| `--export DIR` | off | Do one price check, then write the dashboard to `DIR` as static files (see "Publish a public track record"). |
| `--notify-test` | off | Send one test trade alert to the Telegram chat or webhook you set up, then exit. |
| `--card FILE` | off | With `--long-replay`: also save the result as a picture (SVG). |
| `--long-replay` | off | Replay both strategies on 15-minute, hourly, 4-hour and daily candles, print the table and exit. Touches no fund. |
| `--once` | off | Do one price check, print a summary, and exit (handy for scheduled jobs: run it at least hourly so no candle is skipped). |
| `--version` | | Print the version and exit. |

Environment variables do the same: `MHF_PORT`, `MHF_INTERVAL`, `MHF_SYMBOLS`, `MHF_DATA_DIR`, plus
`TWELVE_DATA_API_KEY` for real XAU/USD gold candles and `MHF_TELEGRAM_TOKEN`, `MHF_TELEGRAM_CHAT_ID`
and `MHF_WEBHOOK_URL` for trade alerts.

## Restarts and resets

- Everything is saved in one file, `data/fund.db`. Stop with Ctrl+C at any time. If saving ever
  fails (a full disk, for example), the dashboard says so and the shutdown message warns you.
- Only one copy can run a fund at a time. Starting a second one on the same `--data-dir` (or a
  scheduled `--once` while the dashboard is open) stops with "This fund is already running".
- Start it again and you see "Resumed fund from 2026-12-18, equity $10,231.40". Positions, trades
  and history continue where they left off, and no candle is ever traded twice.
- The fund only trades while the program is running. Candles that arrive up to an hour late (a
  slow feed, or an hourly `--once` job) are still checked, in order, and filled at the current
  price. Anything older, such as the hours your computer was off, is skipped with a note in the
  activity feed: it does not go back and make trades it missed.
- A demo fund and a live fund never share a folder: resuming one as the other is refused.
- To start over: `python fund.py --reset`, or the **Reset fund** button at the bottom of the
  dashboard. To keep an old fund, use a different `--data-dir` instead.
- `--capital` only matters for a new fund. To change the starting money of an existing fund,
  reset it.

## Add your own strategy in 15 lines

Paste this at the bottom of `hedgefund/strategies.py`, then add `Breakout()` to the `STRATEGIES`
list in that file. That is the only step: the replay, live fund, dashboard and CSV pick it up.
A fund you already saved keeps its original strategies, so run `python fund.py --reset` (or use a
new `--data-dir`) to give the new strategy its own share of the money.

```python
class Breakout(Strategy):
    id = "breakout"
    name = "Breakout"
    description = "Buys when the price closes above its 50-candle high, sells below its 50-candle low."
    warmup = 51
    params = {"lookback": 50}

    def signal(self, candles, in_position):
        n = self.params["lookback"]
        last, window = candles[-1].c, [c.c for c in candles[-n - 1:-1]]
        if not in_position and last > max(window):
            return Signal(action="buy", reason=f"closed at {last:,.2f}, above {n}-candle high")
        if in_position and last < min(window):
            return Signal(action="sell", reason=f"closed at {last:,.2f}, below {n}-candle low")
        return None
```

`candles` holds only finished candles, oldest first (each has `t`, `o`, `h`, `l`, `c`, `v`).
Return a `Signal` to trade or `None` to wait. Long or flat only: "sell" closes the position.

## FAQ

**Is this real money?**
No. It never connects to a broker or exchange account and cannot place real orders. Every dollar
on the screen is pretend.

**Why PAX Gold instead of "real" gold?**
Free gold spot feeds have no history and stop at weekends. PAX Gold (PAXG) is a token backed by one
troy ounce of gold, trades 24/7 on Kraken and has free candle history, so the strategies can use
it exactly like the crypto markets. The dashboard shows the Swissquote XAU/USD spot price next to
it with the difference (basis) so you can see how closely it tracks. Set `TWELVE_DATA_API_KEY` to
trade real XAU/USD candles instead.

**Why long-only?**
To keep it simple and safe to reason about: the fund either owns a market or holds cash. No
shorting and no leverage, so it can never lose more than it put in, and the results compare fairly
with buy-and-hold.

**Why did nothing trade yet?**
That is normal. The strategies only act on finished 15-minute candles and only when their rule is
met: Trend Following waits for the 20-candle average to cross the 50-candle average, which may take
hours or days; Mean Reversion waits for an unusually large dip. The 7-day replay shows how often
they traded recently, and each market card shows how close each rule is to firing.

**Why is buy-and-hold already negative when nothing has happened?**
On the first day the live "Buy & hold (live)" figure starts around -0.31%: that is the fee and
slippage it paid to buy everything at once. The strategies pay theirs only when they trade. This
is why the live verdict waits a day before it replaces the replay's answer.

**What do "points", "max drawdown" and "Sharpe ratio" mean?**
"Beating buy-and-hold by 1.2 points" means the strategies' return minus buy-and-hold's return,
in percentage points (+3.0% vs +1.8% is 1.2 points). Max drawdown is the biggest drop from a
high to a later low, so -6% means the fund was at one point 6% below its best value. The Sharpe
ratio compares return with how bumpy the ride was (higher is better); it appears after 30 price
checks.

**How do I run the tests?**
From the project folder: `python -m unittest discover -s tests` (about a minute or two; no
internet needed).

## Honest limitations

- **Seven days is a tiny sample.** A good or bad replay can be luck. The long replays help, but
  even 1.5 years is one market regime. Watch the live fund for weeks before drawing conclusions.
- **The long replays are still replays.** The strategies' settings were not tuned on them, but
  every replay looks back at prices that are already known. Only the live fund is a true test.
- **Simulated fills.** Trades fill at the last price plus fixed slippage (0.05%) and Kraken's taker
  fee (0.26%). Real orders can fill worse, especially in fast markets.
- **15-minute candles only.** It does not react to moves inside a candle.
- **It only trades while running.** Sleep, shutdowns and network outages leave gaps.
- **PAXG is not spot gold.** It usually tracks within a fraction of a percent, but not always.
- **Free public feeds** can be slow, rate-limited or down. Outages are shown, never hidden.
- **Two simple strategies.** They are teaching examples, not a recommendation.

## Disclaimer

Mini Hedge Fund is an educational tool for paper trading. It is **not financial advice** and
nothing it shows is a recommendation to buy or sell anything. Past results, replayed or live, do
not guarantee future results. Trading real money carries risk, including the loss of everything
you put in.

## More free trading tools

From the same author: each one starts with one command, with no API key or account.

- [Mini Bloomberg](https://github.com/naimkatiman/mini-bloomberg): a 3D market terminal you run in one command, no keys
- [TradeClaw](https://github.com/naimkatiman/tradeclaw): audit a Telegram signal channel before you pay for it
- [TradingRail](https://github.com/naimkatiman/tradingrail): check a signal feed after spread, slippage and delay; CLI, CI gate and MCP server
- [Holy Grail](https://github.com/naimkatiman/holygrail): replay published signals in your browser at the price you could act on

All five on one page: [naimkatiman.github.io/trading](https://naimkatiman.github.io/trading/)

## License

[MIT](LICENSE). Copyright (c) 2026 Naim Katiman.

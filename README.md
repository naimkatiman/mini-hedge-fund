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

**For scripts and AI agents:** `python fund.py --try trend1d --set fast=10 --set slow=30 --json` tests one
rule against buying and holding, after fees, and exits: 0 met the bar, 3 did not. Every setting tried is
counted, so the best of many tries is judged as one of many. More in
[Test one rule, then stop](#test-one-rule-then-stop-for-scripts-and-ai-agents) and [AGENTS.md](AGENTS.md).

![Two simple robots against buy-and-hold over 6 days, 3 weeks, 3 months and 1.5 years](docs/long-replay.svg)

<sub>The long replay on real Kraken prices, 22 Dec 2026: `python fund.py --long-replay`. Over
1.5 years holding lost 38.3% and fell 58.7% at worst. The two robots returned +0.7% and -4.5% and fell
about 14% at worst. In rising markets they have made less than holding.</sub>

- **An honest answer in 10 seconds.** A replay of the last 1.5 years straight away, then the same rules on
  faster candles, each against buy-and-hold.
- **Rules checked on prices held back from the choice.** How they were picked, what they made, and why
  that is still not proof: [docs/RESEARCH.md](docs/RESEARCH.md).
- **Then a live forward test.** A $10,000 paper fund keeps trading on prices it has never seen,
  and survives restarts. That is the real test of any backtest.
- **Fees and slippage are always charged**, and a feed outage is shown as an outage, never
  papered over with made-up prices.
- **Paper money only.** It never connects to a broker or exchange account.
- **Optional extras:** trade alerts on Telegram, Discord or Slack, a picture of the result to
  share, and a public track record on GitHub Pages that updates itself.

![Mini Hedge Fund dashboard](docs/screenshot.png)

## Test one rule, then stop (for scripts and AI agents)

```
python fund.py --try trend1d --set fast=10 --set slow=30 --json
```

One answer, no server, no browser, no questions, done in seconds. It replays the rule on daily Bitcoin,
Ether, Solana and gold prices with fees and slippage, against buying and holding, over the whole
replay and each half. Every setting tried on a robot is counted, in `data/tries.json` (shared with the
dashboard's lab), for as long as its prices are mostly today's: 90 days, on any markets. So trying 20
settings and keeping the best one is judged as 20 tries, not one, even across days and separate runs.

- **Exit 0:** it met the bar: it beat holding over the whole replay and in both halves, and a rule with no
  edge would make money like this over the whole replay less than 5% of the time, counting every try.
  That is a reason to paper trade it, not proof it will make money.
- **Exit 3:** it did not meet the bar. **Exit 1:** no prices came through (it never switches to made-up
  prices by itself; add `--demo` for those). **Exit 2:** a bad command, with the closest valid choice named.
- **Settings:** `trend1d` takes `fast`, `slow`, `atr_stop`, `vol_target`; `breakout1d` takes `high_days`,
  `low_days`, `vol_target`. Leave out `--set` to test the usual settings.
- **Without downloading anything first** (needs [uv](https://docs.astral.sh/uv/)):
  `uvx --from git+https://github.com/naimkatiman/mini-hedge-fund mini-hedge-fund --try trend1d --json`

- **As a plugin for Claude Code** (the skill runs this same command):
  `/plugin marketplace add naimkatiman/mini-hedge-fund`, then `/plugin install mini-hedge-fund@mini-hedge-fund`.
  `--doctor` and `--long-replay` take `--json` too.

Paper money and past prices only: nothing here places an order or takes a broker or exchange key.

## Quick start (30 seconds)

You need Python 3.10 or newer ([python.org/downloads](https://www.python.org/downloads/)).
Nothing else.

1. Get the code: click **Code > Download ZIP** on GitHub and unzip it, or
   ```
   git clone https://github.com/naimkatiman/mini-hedge-fund
   cd mini-hedge-fund
   ```
   **No terminal?** Double-click **`start.bat`** (Windows) or **`start.command`** (Mac) in that
   folder and skip to step 4. The first time on a Mac, right-click `start.command`, choose
   **Open**, then **Open** again.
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

**Something not working?** Run `python fund.py --doctor`. It checks Python, the data folder, the
port, your computer's clock and every price source, and says in plain words what to fix.

No internet? Run `python fund.py --demo` to try it on made-up prices (clearly labelled **DEMO**).
The demo keeps its own fund in `data/demo`, so it never touches your real one.

## What you will see

Within about 10 seconds:

1. **The answer, in one sentence.** For the first month it is the replay's answer, because daily robots
   trade rarely. After that it is the live one, for example "Your strategies are **beating** buy-and-hold
   by 1.2% since Dec 18."
2. **A replay of about 1.5 years.** Both strategies are run over real daily prices and compared with simply
   buying and holding, so you have a result straight away.
3. **A live paper fund** with $10,000 that keeps trading forward, checking prices every minute.
   This is the honest test: does the replay hold up on prices it has never seen?
4. **A strategy table** with profit or loss, win rate, number of trades, the worst fall, and the replay
   result beside the live result.
5. **A market table** for BTC, ETH, SOL and GOLD: price, change over the last 24 hours (measured
   from the candle 24 hours back, the same way for every source), a small chart, and what the robots made there.
6. **Open positions, a trade list** with the reason for every trade (download as CSV), and an
   activity feed.

The terminal also prints one line per price check:

```
12:01:00  equity $10,231.40 (+2.31%)  BTC 47,215  ETH 1,562  SOL 57.9  GOLD 3,658  | 1 trade: trend1d BUY 0.021 BTC @ 47,215
```

## What the robots are waiting for

The daily robots trade rarely, so the dashboard says what each one is waiting for, in its own
rule and with the exact price, closest first:

```
Paper robot Daily Breakout, BTC: buys on a close above $97,410, its highest close of 55 days.   3.1% away
```

That is the robot's rule, not advice. A test replays every day and checks that each trade was
named, at that exact level, the day before. With trade alerts on, you also get one message when a
level comes within 1% of the price.

## Does it hold up? (long replays)

The fund trades once a day. The dashboard also replays both strategies on faster candles: about
**6 days of 15-minute candles, 3 weeks of hourly candles and 3 months of 4-hour candles**, with the same
code, fees and slippage. The **Does it hold up?** table shows each strategy against buy-and-hold in every
period, and says plainly when neither beats it.

You can also get the table straight in the terminal, without starting a fund:

```
python fund.py --long-replay
```

```
Candles  Period     Buy & hold  Daily Trend              Daily Breakout
-------  ---------  ----------  -----------------------  -----------------------
15m      6 days     +3.97%      -1.18% lost (45 trades)  -1.06% lost (40 trades)
1h       3 weeks    -14.68%     -7.54% beat (58 trades)  -8.22% beat (48 trades)
4h       3 months   -40.89%     -8.02% beat (19 trades)  -9.07% beat (26 trades)
1d       1.5 years  -38.31%     +0.70% beat (34 trades)  -4.51% beat (44 trades)

Daily Trend beat buy-and-hold in 3 of 4 periods, up to 1.5 years.
Worst fall over 1.5 years: Daily Trend -14.1%, Daily Breakout -13.8%, buy and hold -58.7%.
```

Add `--card result.svg` to also save the result as a 1200 x 630 picture, sized for link previews
and posts. On the dashboard, **Save as picture** under the table does the same as a PNG.

(Real Kraken prices on 22 December 2026.) The long replays use Kraken's newest 720 candles at each size,
with Coinbase as the backup for hourly and daily candles. They are refreshed every 6 hours and never touch
your paper fund.


### Try your own settings

Under the table, **Try your own settings** replays a daily robot with your rules (say a 10-day and
30-day average instead of 20 and 50) beside its usual ones and holding, on the same days, fees
and slippage. It also splits the replay in half: settings that win in only one half were most
likely fitted to those prices. It also counts the settings you have tried on the same prices
and gives the luck figure for keeping the best of them: "Best of 14 tries on these prices: a robot
with no edge would make money like this about 38% of the time, so this could easily be luck."
Nothing you try touches the paper fund.

The same replay is at `http://127.0.0.1:8765/api/lab?robot=trend1d&fast=10&slow=30` while the
fund is running; `/api/lab` on its own lists every setting and its limits.

## Hunt for new rules (optional)

```
python fund.py --hunt
```

The hunter writes new daily rules, tests each one with fees and slippage, and throws away what
fails. It runs until you stop it (Ctrl+C), carries on where it was when you start it again, and
keeps every idea in `data/hunt/ideas.jsonl`, the killed ones too, with the reason. `--budget 500`
stops after 500 ideas.

Five roles are kept apart so that no part can approve its own idea:

1. **The proposer** writes a rule: a trend, breakout, momentum or dip rule, with or without a trend
   filter, a trailing stop, a time limit and smaller positions in wild markets. It only sees how
   earlier ideas did on the search prices, never on the held-back ones. You can hand it ideas too:
   drop a JSON file such as `{"entry": "breakout", "days": 30, "exit_days": 10}` into
   `data/hunt/inbox/`, written by you or by any AI you like.
2. **The tester** replays the rule on 1 October 2018 to 31 December 2022 (BTC, ETH, SOL and gold
   in equal parts). It needs a Sharpe ratio of 1.0 after fees, at least 10 trades and a gain in
   both halves.
3. **The skeptic** tries to break the rule on the same search prices: doubled fees and slippage
   (Sharpe must stay at 0.5 or more), each market left out in turn (it must still make money) and
   its settings 20% shorter and longer (three in four must keep half its Sharpe). It can reject a
   rule but never change it, and it uses up no held-back look.
4. **The judge** gives the rule one look at the held-back prices, from 1 January 2023 to the day
   the hunter first ran. It needs a **Sharpe ratio of 1.5 after fees**, and the chance that a rule
   with no edge does this well, adjusted for every rule it has ever judged, must stay under 5%.
   The more ideas you try, the harder this gets, and that is the point. Only one rule per
   family (the same entry signal with main settings within about half of each other) gets this
   look, so a crowd of near-copies cannot use up the held-back prices.
5. **Paper trading.** A survivor gets its own $10,000 of paper money from the day it passes. Those
   prices did not exist when it was chosen, so this is the only truly unseen test. The
   dashboard marks it ready for you once its paper record has a Sharpe of 1.5 or more after fees
   and under a 1% chance that luck did it. That rarely takes less than half a year, and a good
   rule often needs more than a year. One that is not ready after 730 days is dropped. About 6 in
   100 rules with no edge still get through over those two years, so ready never means proven.

**The weekly review.** Once a week the hunter takes the best survivor still standing, changes one
setting (a different one each week) and lets the new version fight it. The challenger counts as
another try, must pass every gate and beat the old version on both the search and the held-back
prices. A winner replaces the old version and starts its paper record from zero.

Every hunted rule trades behind the same **risk wall** in every test and on paper, so what
passed is what paper trades:

- **One trade can lose at most 2% of the rule's money** before its stop. A rule without a trailing
  stop is charged as if it had one 3 average daily ranges away, so wild markets get smaller positions.
- **Smaller positions after a fall:** full size until the rule is 10% under its high, shrinking to a
  quarter at 30% under.
- **No new position right after missing prices** (a gap of 3 days or more).
- **Too good is flagged:** a survivor whose paper Sharpe is above 3, and more than twice what it
  scored on the held-back prices, is marked "better than its tests" and cannot be approved until
  that passes. The usual cause is a price error, not genius.

The fund's own two robots keep their documented sizing, so their record and docs/RESEARCH.md stay
comparable.

`python fund.py --approve ID` records that you approve a ready rule, with its exact settings and
paper numbers, in `data/hunt/approvals.jsonl`. That is all it does. Mini Hedge Fund is paper-only
by design and will stay that way: it has no connection to any broker or exchange, takes no API
keys and never places a real order. If you ever trade a rule for real, that happens somewhere
else, under your own control.

**Does the hunter work?** `python scripts/hunt_selftest.py` runs it on made-up prices where the
answer is known. On random prices (no rule has an edge), 300 ideas gave 0 survivors, and the
skeptic stopped every one before it reached the held-back prices (11 would have without it). On prices
with a planted trend (a hidden drift of 0.3% a day that flips about every 60 days), 300 ideas
gave 5 survivors from 8 looks at the held-back prices, the best with a Sharpe of 1.74. So it does not invent edges, and it finds
a real one, though only a clear one: the price of counting every try. The workflow runs this test
before every real hunt.

**Real runs** (24 December 2026, 2,000 ideas each, prices from Binance's public data): 0 survived
every time. On the first, 1,335 rules were judged on the held-back prices, mostly near-copies of
20-to-30-day breakouts, and the best two (Sharpe 1.60 and 1.52) failed the luck test after that
many looks. With one look per family, the third run judged 208 rules and the best scored a Sharpe
of 1.47 after fees, under the bar. The workflow "Strategy hunt on real prices" repeats it.

Be clear about what the bar means. The two robots this fund trades scored a Sharpe of 0.85 and
0.78 on the 2023 to 2026 prices (see [docs/RESEARCH.md](docs/RESEARCH.md)), so neither would pass.
Those years were also looked at once when the two robots were chosen, so they are not perfectly
fresh, which is one more reason the paper period decides. A hunt that ends with no survivors is a
real result, not a bug. The workflow "Strategy hunt on real prices" runs it on GitHub for you.

## Trade alerts on your phone (optional)

Get a message every time the paper fund trades, with the reason and where the fund stands
against buy-and-hold:

```
Daily Trend bought 0.021 BTC at $47,215.00.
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
(`index.html`, `state.json`, `trades.csv`, a `badge.svg` for your README, `share-card.svg`, `summary.json`
and `ledger.jsonl`, the day-by-day record).
Any static host can serve it, and nothing on the published page can change the fund.

To have GitHub run it for you every 30 minutes, for free, on your fork:

1. **Settings > Pages > Source**: choose **GitHub Actions**.
2. **Settings > Secrets and variables > Actions > Variables**: add `TRACK_RECORD` with the value `on`.
3. **Actions > Public track record > Run workflow** to start it now.

The fund is saved on a branch called `track-record-data` (replaced on every run, so it stays
small). The page says plainly that it is a published paper fund.

### A record that is hard to rewrite

A public track record is only worth something if old days can't be quietly improved. Every run
writes `ledger.jsonl`: one line per UTC day with that day's trades, the fund's value and the
fingerprint (SHA-256) of the day before. Change one old trade and every later day stops
matching. Anyone can check a published record:

```
python fund.py --verify ledger.jsonl
```

It prints `OK` or names the first day that no longer fits. Run `python fund.py --verify` on your
own machine to also check the record against the fund's saved trades.

Be clear about what this does not prove: whoever owns the repository could rebuild the whole file
from scratch. What an outsider can check is when each day first appeared. The workflow adds each
day to the branch `track-record-ledger` as an ordinary commit and never force-pushes it, so the
commit dates GitHub shows for that branch are the public timestamps. Today's line is rewritten
until the day is over; earlier days are never touched. If the fund is reset, the record no longer
matches it and the workflow stops publishing, so start a fresh record on purpose (delete the
`track-record-ledger` branch) rather than by accident. For trade alerts from it, add
`MHF_TELEGRAM_TOKEN` and `MHF_TELEGRAM_CHAT_ID` (or `MHF_WEBHOOK_URL`) as repository **secrets**.

## How the two strategies work

The $10,000 is split equally between the strategies, and each strategy splits its share equally
across the four markets. Each strategy only looks at **finished** daily candles, so it decides once a day,
just after midnight UTC.

**Daily Trend** ("ride the wave")
Buys when the average price of the last 20 days climbs above the average of the last 50. The dashboard calls
these **EMA 20** and **EMA 50** (averages that give recent days more weight). Sells when the 20-day average is
below the 50-day one, or when the price closes a long way (3x its typical daily range, the "ATR") under its
best close since the buy.

**Daily Breakout** ("buy strength")
Buys when a market closes above its highest close of the last 55 days. Sells when it closes below its lowest
close of the last 20.

**Both put in less money when prices swing hard.** A market that swings up to 40% a year gets its full share.
One that swings 80% gets half, and the rest stays in cash. On 2023-2026 prices the rules alone cut the worst
fall from 70% to 40% (breakout) and 30% (trend), and this sizing cut it further, to 28% and 23%.

**When a fund starts, or was off for days,** each rule goes straight to the position it would hold now. It
joins a move that is already running, or sells if the move ended while the fund was off.

**Funds you started earlier** keep the original 15-minute robots (Trend Following and Mean Reversion), so
their record stays honest. Fees took nearly all of their money in a 3-year test, so
`python fund.py --reset` is worth it: it wipes that fund and starts one with the daily robots.

**Buy & Hold** is the yardstick, not a strategy: it puts equal money into every market on day one
and never touches it. If the strategies cannot beat this, they are not adding value.

## Data sources

All feeds are public and need no key or account.

| Market | Where the price comes from | Backups, in order | Notes |
|--------|----------------------------|-------------------|-------|
| BTC/USD | Kraken | Coinbase, then Binance | Coinbase takes over after 3 Kraken failures in a row (prices and candles are counted separately). Binance fills any gap straight away |
| ETH/USD | Kraken | Coinbase, then Binance | |
| SOL/USD | Kraken | Coinbase, then Binance | |
| Gold (PAXG) | Kraken PAX Gold | Binance | Swissquote XAU/USD spot shown beside it as a reference only ("market closed" at weekends, "unavailable" if the feed fails) |
| Gold (XAU/USD), optional | Twelve Data | none | Only if you set `TWELVE_DATA_API_KEY` (free key); replaces the PAXG price. The daily robots still decide on PAXG's daily candles |

Binance prices come from its public market-data site (`data-api.binance.vision`) and are in USDT, a
dollar stablecoin that usually trades within 0.1% of the US dollar. It is only used when Kraken
and Coinbase can't be reached, which happens on some networks and in some countries.

Each market on the dashboard shows which source is active. If a feed is down, the dashboard says so;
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
| `--doctor` | off | Check everything a first run needs (Python, folder, port, clock, each price source) and exit. Changes nothing. |
| `--notify-test` | off | Send one test trade alert to the Telegram chat or webhook you set up, then exit. |
| `--card FILE` | off | With `--long-replay`: also save the result as a picture (SVG). |
| `--long-replay` | off | Replay both strategies on 15-minute, hourly, 4-hour and daily candles, print the table and exit. Touches no fund. |
| `--try ROBOT` | off | Test one daily rule (`trend1d` or `breakout1d`) against buying and holding, print the answer and exit. Counts every try on the same prices. Exit 0: met the bar, 3: did not, 1: no prices, 2: bad command. |
| `--set NAME=VALUE` | | With `--try`: a setting to change, such as `--set fast=10`. Repeat for more. |
| `--json` | off | With `--try`, `--doctor` or `--long-replay`: print the answer as JSON. |
| `--serve` | off | Start the dashboard without the note for scripts. With no terminal attached (a script, a service or an AI agent), a plain start first prints how to get one answer that ends by itself with `--try`, then starts the dashboard as usual. `--serve` leaves that note out. |
| `--once` | off | Do one price check, print a summary, and exit (handy for scheduled jobs: run it at least hourly so no candle is skipped). |
| `--version` | | Print the version and exit. |

Environment variables do the same: `MHF_PORT`, `MHF_INTERVAL`, `MHF_SYMBOLS`, `MHF_DATA_DIR`, plus
`TWELVE_DATA_API_KEY` for real XAU/USD gold prices and `MHF_TELEGRAM_TOKEN`, `MHF_TELEGRAM_CHAT_ID`
and `MHF_WEBHOOK_URL` for trade alerts.

## Restarts and resets

- Everything is saved in one file, `data/fund.db`. Stop with Ctrl+C at any time. If saving ever
  fails (a full disk, for example), the dashboard says so and the shutdown message warns you.
- Only one copy can run a fund at a time. Starting a second one on the same `--data-dir` (or a
  scheduled `--once` while the dashboard is open) stops with "This fund is already running".
- Start it again and you see "Resumed fund from 2026-12-18, equity $10,231.40". Positions, trades
  and history continue where they left off, and no candle is ever traded twice.
- The fund only trades while the program is running. If it was off, the daily robots go straight to the
  position their rule holds now, at the current price. They do not go back and make trades they missed.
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
    description = "Buys when the price closes above its 50-day high, sells below its 50-day low."
    timeframe = DAY  # leave this out to decide every 15 minutes (fees add up fast)
    warmup = 51
    params = {"lookback": 50}

    def signal(self, candles, in_position):
        n = self.params["lookback"]
        last, window = candles[-1].c, [c.c for c in candles[-n - 1:-1]]
        if not in_position and last > max(window):
            return Signal(action="buy", reason=f"closed at {last:,.2f}, above {n}-day high")
        if in_position and last < min(window):
            return Signal(action="sell", reason=f"closed at {last:,.2f}, below {n}-day low")
        return None
```

`candles` holds only finished candles, oldest first (each has `t`, `o`, `h`, `l`, `c`, `v`).
Return a `Signal` to trade or `None` to wait. Long or flat only: "sell" closes the position. Add a `size(self, candles)`
method returning 0 to 1 to put in only part of the money.

## FAQ

**Is this real money?**
No. It never connects to a broker or exchange account and cannot place real orders. Every dollar
on the screen is pretend.

**Why PAX Gold instead of "real" gold?**
Free gold spot feeds have no history and stop at weekends. PAX Gold (PAXG) is a token backed by one
troy ounce of gold, trades 24/7 on Kraken and has free candle history, so the strategies can use
it exactly like the crypto markets. The dashboard shows the Swissquote XAU/USD spot price next to
it with the difference (basis) so you can see how closely it tracks. Set `TWELVE_DATA_API_KEY` to
trade at real XAU/USD prices instead. The daily robots still take their signals from PAXG's daily candles,
because the free Twelve Data plan is too small for the daily history. The two prices usually differ by a
fraction of a percent.

**Why long-only?**
To keep it simple and safe to reason about: the fund either owns a market or holds cash. No
shorting and no leverage, so it can never lose more than it put in, and the results compare fairly
with buy-and-hold.

**Why did nothing trade yet?**
That is normal. The strategies decide once a day and stay in cash while a market is falling, which can last
for months. The replay shows how often they traded over the last 1.5 years.

**Why is buy-and-hold already negative when nothing has happened?**
On the first day the live "Buy & hold (live)" figure starts around -0.31%: that is the fee and
slippage it paid to buy everything at once. The strategies pay theirs only when they trade. This
is why the live verdict waits a month before it replaces the replay's answer.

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

- **The profit is not proven.** On prices held back from the choice, a rule with no edge would have done this
  well about 8% of the time. Details: [docs/RESEARCH.md](docs/RESEARCH.md).
- **They can trail for years.** From 2023 to 2026 holding made more, with a much deeper fall.
- **Every replay looks back** at prices that are already known. Only the live fund is a true test.
- **Simulated fills.** Trades fill at the last price plus fixed slippage (0.05%) and Kraken's taker
  fee (0.26%). Real orders can fill worse, especially in fast markets. Every price check also
  measures half of Kraken's bid-ask gap, and the dashboard's **Bid-ask gap** shows it against the
  0.05% charged, so you can see whether the fixed charge covers the quoted spread. It is the
  quoted gap at check times only, not how deep the market is.
- **One decision a day.** It does not react to a crash until the daily candle has closed.
- **It only trades while running.** Sleep, shutdowns and network outages leave gaps.
- **PAXG is not spot gold.** It usually tracks within a fraction of a percent, but not always.
- **Free public feeds** can be slow, rate-limited or down. Outages are shown, never hidden.
- **Two simple strategies.** They are teaching examples, not a recommendation.
- **Paper only, on purpose.** There is no real-order code and none is planned. An approved rule is
  a record of your decision, not an order.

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

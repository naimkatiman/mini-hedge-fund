---
name: try-trading-rule
description: Tests whether a simple daily trading rule would have beaten buying and holding, after fees and slippage. Use when the user asks whether a moving-average cross (for example 10/30 or 20/50 days) or a breakout rule (buy above the highest close of N days, sell below the lowest of M) would have worked on Bitcoin, Ether, Solana or gold (PAX Gold), whether it beats buy and hold, or whether the best of several settings they tried is just luck. Replays about 1.5 years of daily Kraken prices, checks the whole replay and each half against holding, and counts every setting tried across runs. Not for stocks or other markets, live prices, trade ideas, forecasts or placing orders.
license: MIT
---

# Try a trading rule

Runs with Python 3.10 or newer (standard library only). Downloads public daily prices from Kraken, with Coinbase and Binance as backups. Needs no account or key, and places no orders.

## 1. Run it

The command line is `scripts/fund.py` inside this skill's folder. Call it by its full path. Use `python3` (on Windows, `python`). Check `python3 --version` first; below 3.10, say so and stop.

Always pass `--data-dir ~/.mini-hedge-fund`, so every try is counted in the same place whichever folder you run from. With `--demo` (made-up prices), use `--data-dir ~/.mini-hedge-fund/demo`, so made-up tries stay out of the real count.

Only tries run through this tool are counted. If the user already tried settings somewhere else, run each of those settings here too, or say plainly that the luck figure counts only the tries run here and so flatters their best one.

| The user wants | Command |
|---|---|
| A moving-average cross | `python3 <skill>/scripts/fund.py --try trend1d --set fast=10 --set slow=30 --json --data-dir ~/.mini-hedge-fund` |
| A breakout rule | `python3 <skill>/scripts/fund.py --try breakout1d --set high_days=40 --set low_days=15 --json --data-dir ~/.mini-hedge-fund` |
| The usual rules on four candle sizes | `python3 <skill>/scripts/fund.py --long-replay --json` |
| Why prices don't come through | `python3 <skill>/scripts/fund.py --doctor --json --data-dir ~/.mini-hedge-fund` |

Settings:
- `trend1d` (buys when the fast average crosses above the slow one): `fast` 2 to 100 days, `slow` 5 to 300, `atr_stop` 0 to 10 (a trailing stop in average daily ranges, 0 is off), `vol_target` 0 to 2 (smaller positions in wild markets, 0 is always full size).
- `breakout1d`: `high_days` 5 to 250, `low_days` 5 to 250, `vol_target` as above.
- Leave out `--set` to test the usual settings. Add `--symbols BTC` (or `ETH`, `SOL`, `GOLD`, comma-separated) for fewer markets.

Exit 0 means the rule met the bar and 3 means it did not; both are answers, not crashes. Exit 1 means no prices came through, or the count of tries can't be kept: read `error` and `fix`, and offer `--demo` (made-up prices, for trying the tool) only when no prices came through. Exit 2 means a bad command: a wrong robot or setting gets `error` and `fix` naming the closest valid choice; a wrong option prints its reason on stderr. Fix it and run again.

## 2. Read the result

- **verdict:** `met_the_bar` only if the rule beat holding over the whole replay and in both halves, and a rule with no edge would make money like this less than 5% of the time, counting every try. Not meeting it is common.
- **numbers:** the rule, its usual settings and holding, for the whole replay and each half, after fees and slippage.
- **tries_on_these_prices and luck:** every setting tried on this robot in the last 90 days of prices is counted, across runs. Trying more settings makes the best one less convincing, not more.
- **prices:** the markets used, the newest daily candle and the source. `synthetic` is true only with `--demo`. Gold is Kraken's PAX Gold token, which tracks the gold price. Each period's `span` gives its real length: if only Coinbase answers, the replay is shorter than 1.5 years.
- **warnings:** markets left out because no source answered, and anything wrong with the count.

## 3. Tell the user

Give the verdict first, then the rule against holding over the whole replay and each half, and the number of tries counted. Don't delete the tries file or change `--data-dir` to reset the count. Never say a rule will make money: met the bar means worth paper trading, nothing more. The live paper fund is in the full repository (https://github.com/naimkatiman/mini-hedge-fund), not in this plugin, and it trades only the usual settings. Past prices only, and this is research, not investment advice.

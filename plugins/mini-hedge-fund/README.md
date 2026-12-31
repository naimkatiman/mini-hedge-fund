# Mini Hedge Fund Rule Test

Find out whether a simple trading rule would have beaten just buying and holding, before you trust it.

Ask the assistant something like "Would a 10/30 moving average on Bitcoin have beaten holding?" or "I tried 14 settings, is the best one luck?" It replays the rule on about 1.5 years of daily prices for Bitcoin, Ether, Solana and gold (PAX Gold), then gives you:

- **The rule against holding**, after fees and slippage on every trade, over the whole replay and each half.
- **A bar it must meet:** beat holding everywhere, with luck an unlikely explanation.
- **An honest count of tries:** every setting tried is counted across runs, so the best of 20 tries run here is judged as one of 20.

"Did not meet the bar" is a common and honest answer. A pass is not a promise, and this is not investment advice.

## What it runs and what it sends

The skill runs the Mini Hedge Fund command line tool included in this plugin, with Python 3.10 or newer and nothing else to install. It downloads public daily prices from Kraken, Coinbase or Binance, and sends them nothing about you. It keeps a count of the settings tried in `~/.mini-hedge-fund/tries.json`. See PRIVACY.md for every file and host. It needs no account or key, never connects to a broker or exchange account, and places no orders.

The assistant you use still sees what you share with it, under its own privacy terms.

## Install in Claude Code

    /plugin marketplace add naimkatiman/mini-hedge-fund
    /plugin install mini-hedge-fund@mini-hedge-fund

Or from a terminal: `claude plugin marketplace add naimkatiman/mini-hedge-fund`, then `claude plugin install mini-hedge-fund@mini-hedge-fund`.

## Help

Source, the full paper fund dashboard and issues: https://github.com/naimkatiman/mini-hedge-fund

MIT licensed. Made by Naim Katiman.

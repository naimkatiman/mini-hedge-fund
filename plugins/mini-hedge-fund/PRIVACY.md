# Mini Hedge Fund privacy

Applies to the Mini Hedge Fund Rule Test plugin and the commands its skill runs: `--try`, `--long-replay` and `--doctor`. The full paper fund dashboard is not part of the plugin.

- **What it collects:** nothing. There are no accounts, analytics, tracking or logs sent to us.
- **Network:** `--try` and `--long-replay` download public prices from Kraken, Coinbase or Binance. `--doctor` also checks Swissquote's public gold price. If you have set `TWELVE_DATA_API_KEY` yourself, `--long-replay` and `--doctor` use Twelve Data for gold with that key. These requests carry nothing about you beyond what any web request does. Installing the tool downloads it from GitHub, under GitHub's terms.
- **On your computer:** `--try` keeps the count of settings tried in `tries.json` in the data folder you choose, with a `tries.json.lock` file beside it, and `tries.json.bad` if an old count was damaged. `--doctor` may leave an empty `fund.lock`. `--long-replay` writes nothing.
- **Your assistant:** an AI assistant that runs the tool sees the results. Its own privacy terms cover that.
- **Questions:** open an issue at https://github.com/naimkatiman/mini-hedge-fund/issues.

Last updated: 31 December 2026.

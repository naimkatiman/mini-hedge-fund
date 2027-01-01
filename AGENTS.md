# Notes for AI agents

## Using Mini Hedge Fund for someone

The job: answer "would this simple trading rule have beaten just buying and holding, after fees?"
for Bitcoin, Ether, Solana and gold, on past daily prices, with paper money.

```
python fund.py --try trend1d --set fast=10 --set slow=30 --json
```

- Runs once and exits in seconds. No server, browser, prompt, account or API key.
- Robots and their settings: `trend1d` (`fast`, `slow`, `atr_stop`, `vol_target`) and `breakout1d`
  (`high_days`, `low_days`, `vol_target`). No `--set` tests the usual settings.
- Exit codes: 0 met the bar, 3 did not, 1 no prices came through, 2 bad command. A bad command's
  `error` and `fix` name the closest valid choice.
- Read `verdict`, `summary`, `bar` and `luck` first. `numbers` has the rule, its usual settings and
  holding for the whole replay and each half. `prices.synthetic` is true only with `--demo`.
- Every try of a robot is counted across runs, on any markets, for 90 days of prices, in the file named
  by `tries_counted_in` (`<data-dir>/tries.json`). Report `tries_on_these_prices` with the result. Run
  from the same folder each time, and don't delete that file or switch `--data-dir` to reset the count:
  the luck figure is only honest when it counts every try.
- Don't tell the user a rule will make money. Met the bar means "worth paper trading", nothing more.
- Paper only. Nothing in this repo places orders or accepts a broker or exchange key, and it must stay
  that way.
- Running `python fund.py` with no options starts a dashboard that runs until it is stopped, so don't
  run it to get an answer. Use `--try`, or the other one-shot commands below, which exit by themselves.

Other one-shot commands: `--long-replay` (the usual rules on four candle sizes against holding),
`--doctor` (what a first run needs, and the fix for each problem), both with `--json`, and `--once`
(one price check for the saved paper fund). `--doctor` exits 1 when something needs fixing.

## Working on the code

- `plugins/mini-hedge-fund/` is the plugin for Claude Code and Codex. Its scripts are a copy of
  `fund.py` and `hedgefund/*.py`, made by `python scripts/build_plugin.py`. Rebuild it after changing
  the engine; a test fails when it is out of date.

- Python 3.10+ standard library only. No dependencies, and no API key needed to run.
- Tests: `python -m unittest discover -s tests` (offline). Design notes: `docs/DESIGN.md`.
- A feed outage is shown as an outage. Never fill gaps with made-up prices outside `--demo`.

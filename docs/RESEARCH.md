# Why the daily robots

New funds trade two rules on daily candles. This page shows how they were picked, how they did on
prices held back from the choice, and what that does not prove.

## What was wrong before

The first robots decided every 15 minutes. One round trip costs 0.62% (0.26% fee and 0.05% slippage,
twice), and each robot made 1,000 to 1,600 round trips per market between January 2024 and December 2026.
Trading each market alone over that time, both lost more than 99% of their money in all four markets.
Funds already saved with them keep them, so their record stays honest. New funds do not get them.

## How the new rules were picked

40 versions (10 rules, daily and 4-hour candles, with and without sizing) were compared on prices up to
31 December 2022 only. The two kept are old, well-known rules with their usual settings:

- **Daily breakout:** buy on the highest close in 55 days, sell on the lowest close in 20.
- **Daily trend:** buy when the 20-day average crosses above the 50-day average. Sell when it is below, or
  when the price closes 3 average daily ranges under its high.

Both put less money in when a market swings hard: full size up to 40% a year, half size at 80%.

## How they did on prices held back

1 January 2023 to 21 December 2026, looked at once after the choice. BTC, ETH, SOL and gold (PAXG) in equal
parts, fees and slippage charged.

| Rule | Return | Worst fall | Sharpe | Chance a rule with no edge does this well |
|---|---|---|---|---|
| Daily breakout | +86.5% | -27.9% | 0.85 | 7.5% |
| Daily trend | +67.8% | -22.6% | 0.78 | 8.7% |
| Dip buyer, daily | +6.0% | -26.3% | 0.17 | 32.1% |
| Buy and hold | +192.5% | -70.2% | 0.75 | 7.7% |

Both rules made money in each of the four markets. A second simulator, written separately, gave +86.7%
and +67.6%.

## What this does not prove

- **They made less than holding.** What they bought was a smaller fall: under 28% instead of 70%.
- **The profit could still be luck.** The usual bar is 5%, and both are above it.
- **The four markets are not four separate tests.** Three are cryptocurrencies that move together, and all four
  were picked knowing they had survived.
- **Most trades lose.** 48% (breakout) and 40% (trend) made money here, and about 30% over the last 1.5 years.
  A few long moves pay for the rest, so expect months of small losses.
- **Real orders can fill worse** than the simulated ones.

## Run it yourself

```
python scripts/research.py             # the table above and the 2018-2022 one, in under a minute
python scripts/research.py --classic   # the original 15-minute robots since 2024, a minute or two
```

It uses the fund's own code and Binance's public prices. No key, nothing to install. The numbers move a little
as new days are added.

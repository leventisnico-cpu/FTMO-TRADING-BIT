# TJR liquidity-sweep model: result

**Verdict: NOT PROVEN.** Run once, 2026-12-28, on 2020-2023 with the rules committed beforehand in
`RULES.md` (commit `92b99d6`). The primary version lost 0.23R per trade after costs over 81 trades,
with a maximum drawdown of 22.1R (16.6% of the account at 0.75% risk per trade). It failed both
parts of the screen (at least 100 trades, mean above zero), so 2024-2025 was not opened.

## All six variants, 2020-2023, NAS100 and US500

| variant | trades | mean R after costs | 95% interval | before costs | under stress | win rate | profit factor | max drawdown |
|---|---|---|---|---|---|---|---|---|
| **V1 primary** | **81** | **-0.229** | -0.55 to +0.11 | -0.035 | -0.354 | 33% | 0.71 | 22.1R |
| V2 bias, first target 1.5R | 8 | +0.264 | -0.75 to +1.32 | +0.400 | +0.161 | 50% | 1.45 | 3.6R |
| V3 stop at the sweep extreme | 76 | -0.094 | -0.38 to +0.20 | -0.010 | -0.155 | 42% | 0.84 | 19.4R |
| V4 entries until 15:00 | 746 | -0.216 | -0.37 to -0.05 | -0.048 | -0.352 | 26% | 0.74 | 167.0R |
| V5 fixed 2R exit | 81 | +0.029 | -0.26 to +0.31 | +0.229 | -0.096 | 31% | 1.05 | 10.5R |
| V6 1-minute retrace | 145 | -0.215 | -0.47 to +0.05 | -0.021 | -0.358 | 31% | 0.74 | 35.5R |

## What it means

- **No convincing edge even with free trading.** V1, V3, V4 and V6 are slightly negative before any
  cost. V2 and V5 are positive, on 8 and 81 trades.
- **Costs then decide it.** V1's median stop is 0.16% of price, so spread and slippage take about
  0.19R per trade.
- **V4 is the strongest evidence**, because it has 746 trades. Its whole interval is below zero.
- **V2 and V5 are not winners.** V2 has 8 trades. V5's interval runs from -0.26R to +0.31R and it
  loses under stress costs. `RULES.md` said in advance that neither could rescue V1.
- **Sweep-model variants tried so far: 15** (six here; families 5, 6, 7, 11 and 13; two 5-step exits
  on family 13; two in Trading-bot-2.0). With that many tries, a small positive result is expected
  by luck.

By year, V1: 2020 -0.08R (24 trades), 2021 -0.30R (18), 2022 -0.04R (23), 2023 -0.65R (16).
NAS100 -0.39R (46), US500 -0.01R (35). Longs -0.32R (47), shorts -0.10R (34).

The project's paper trading loop refuses stops closer than about 0.3% of price. Only 19 of V1's 81
trades have a wider stop (+0.18R, too few to read). In V4 it is 210 trades at -0.03R.

## What this does not show

- It does not show that TJR loses money. He trades with discretion and says he leaves the exact
  steps out on purpose. This is one mechanical reading, with every guess marked in `RULES.md`.
- V1 trades about 20 times a year. Even a real edge of that size could not be confirmed on two
  out-of-sample years, so the 100-trade bar for 2024-2025 was out of reach for V1 from the start.
- The data are CFD index prices from one free provider, with holes in early 2023. 883 of 1,043
  weekdays were usable. Futures would be cheaper, but the before-cost column already covers that.

## Checks

- **Fills:** the same fill code on family 13's 697 trades gives -0.039R against -0.056R from the bot's
  tick engine (correlation 0.98), so 1-minute fills here are slightly generous, not harsh.
- **Inside a bar:** no trade in any variant depended on whether the stop or the target came first.
- **Look-ahead:** the loader reads only the split's dates, and a test shows that a later bar cannot
  change a signal.

## Notes added after the run

- The swing in rule 3 is TJR's own, not a guess: "a high consists of an up candle, then a down
  candle", at the highest wick of the two
  ([The ONLY Liquidity Guide](https://sozai.app/transcript/only-liquidity-guide-need/)). `RULES.md` is
  left as it was committed. The rule itself is unchanged.
- The project's TJR skill applied similar rules to QQQ and SPY on 8 to 18 December 2026 to write worked
  examples, and looked at the outcomes. Those days are no longer unseen.
- Review found that a 1-minute swing already broken before the retrace could still trigger an entry.
  `Params.fresh_break=True` requires a new break. It is off by default, so the published run still
  reproduces. Run again on 2020-2023 with it on, after the result was known: V1 79 trades at -0.235R
  (interval -0.56 to +0.11), V2 7 at +0.446R, V3 75 at -0.082R, V4 741 at -0.248R (interval -0.40 to
  -0.09), V5 79 at +0.005R, V6 137 at -0.211R. The verdict does not change.

## Next

2024-2025 (and 2026) stay unused for a different idea. Do not adjust these rules and run 2020-2023 again.
Per `SPEC.md`, the next step after a red gate is a different strategy family.

Reproduce, with NAS100 and US500 1-minute bars in `data/bars`:
`uv run python research/tjr/backtest.py --bars data/bars --split insample`

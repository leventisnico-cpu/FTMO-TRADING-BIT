# More trades: the SPY dip rule on QQQ, IWM and DIA

Pre-registered 2026-12-15, before any QQQ, IWM or DIA number was computed.

## Why

Nico's goal is about $1,000 a day. The SPY rule makes about +0.19 R a trade on
2020-2026 but only about 29 trades a year. Pre-market conditions and 13 intraday
families failed earlier, so the remaining honest lever is more trades with the same
untuned rule on other liquid index ETFs.

## Rule (unchanged from `tools/spy_dip.py` as of commit ebd40d2)

Three long entries (2-day RSI < 10 above the 200-day average; three lower closes above
the 200-day average; close in the bottom 10% of the day's range), entry at the next
open, 1R = ATR(14), stop 1R, half at +1R then stop to breakeven, a quarter at +1.25R
then stop to +1R, the rest trails 1R below the highest high, no time exit. 2 cents per
share per side. One position per ETF at a time. No parameter is changed for any ETF.

## Test

* Data: Yahoo daily bars, as `spy_dip.py fetch`.
* In-sample: 2013-01-01 to 2019-12-31. An ETF passes if it has at least 100 trades,
  average above +0.10 R and profit factor above 1.2.
* Out-of-sample: 2020-01-01 to now, run once and only for the ETFs that pass.
* Reported for SPY plus the passing ETFs on 2020+: trades a year, average R, win rate,
  longest losing streak, max drawdown and yearly profit at 1% risk per trade on 100k,
  and how often trades overlap in time.
* If no ETF passes, the routine stays SPY only. Nothing live changes from this note
  without Nico's decision.

## Results (2026-12-15, run once)

In-sample 2013-2019 (pass: >= 100 trades, avg > +0.10 R, PF > 1.2):

| ETF | trades | avg R | win | PF | verdict |
|---|---|---|---|---|---|
| SPY (for reference) | 190 | +0.068 | 54.2% | 1.14 | would fail this bar |
| QQQ | 189 | +0.142 | 55.6% | 1.30 | **PASS** |
| IWM | 179 | -0.079 | 47.5% | 0.86 | fail |
| DIA | 205 | +0.013 | 49.3% | 1.02 | fail |

Out-of-sample 2020-01-01 to 2026-12-15, SPY and QQQ:

| | trades | avg R | win | PF |
|---|---|---|---|---|
| SPY | 200 | +0.185 | 55.5% | 1.40 |
| QQQ | 196 | +0.129 | 54.6% | 1.27 |
| combined | 396 (57 a year) | +0.157 | 55.1% | 1.33 |

At a fixed 1% of 100k per trade the pair made about 8,900 USD a year (SPY alone about
5,400), with a max drawdown of -13,315 USD and a longest losing streak of 7. The two
enter on the same day on 49% of entry days, so losses cluster. By year (trades / R):
2020 52/+1.7, 2021 58/+9.0, 2022 59/+1.6, 2023 56/+28.0, 2024 58/+16.5, 2025 54/+6.6,
2026 59/-1.2.

**Verdict:** QQQ passes and holds up out of sample; it roughly doubles the trade count
and adds about 65% to yearly profit at the same risk. IWM and DIA do not qualify. It
remains far from 1,000 USD a day: that would need about 28x more capital or risk.
Adding QQQ to the live paper routine is Nico's decision.

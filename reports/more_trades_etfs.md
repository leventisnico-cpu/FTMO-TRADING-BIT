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

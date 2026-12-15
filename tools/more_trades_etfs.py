"""SPY dip rule, unchanged, on QQQ, IWM and DIA (pre-registered in reports/more_trades_etfs.md).

Usage:
  uv run python tools/more_trades_etfs.py insample
  uv run python tools/more_trades_etfs.py oos QQQ IWM   # only ETFs that passed in-sample
"""

from __future__ import annotations

import sys

import numpy as np
import pandas as pd
import spy_dip as sd

ETFS = ("QQQ", "IWM", "DIA")
IS_START, IS_END, OOS_START = "2013-01-01", "2019-12-31", "2020-01-01"


def trades(symbol: str, start: str, end: str) -> pd.DataFrame:
    sd.SYMBOL = symbol
    if not sd._csv().exists():
        sd.fetch()
    t = sd.simulate(sd.load(), start, end)
    t = t[~t.exits.str.contains("open")].copy()
    t["symbol"] = symbol
    return t


def summary(t: pd.DataFrame) -> str:
    r = t.r.astype(float)
    pf = r[r > 0].sum() / -r[r <= 0].sum()
    win = 100 * (r > 0).mean()
    return f"{len(t):4d} trades  avg {r.mean():+.3f} R  win {win:.1f}%  PF {pf:.2f}"


def insample() -> None:
    for s in ("SPY", *ETFS):
        t = trades(s, IS_START, IS_END)
        r = t.r.astype(float)
        pf = r[r > 0].sum() / -r[r <= 0].sum()
        ok = len(t) >= 100 and r.mean() > 0.10 and pf > 1.2
        print(f"{s}: {summary(t)}  -> {'PASS' if ok else 'FAIL'}")


def oos(symbols: list[str]) -> None:
    allt = pd.concat([trades(s, OOS_START, "2100-01-01") for s in ("SPY", *symbols)])
    for s, t in allt.groupby("symbol"):
        print(f"{s}: {summary(t)}")
    allt["entry_date"] = pd.to_datetime(allt.entry_date)
    allt = allt.sort_values("entry_date").reset_index(drop=True)
    years = (pd.Timestamp.now() - pd.Timestamp(OOS_START)).days / 365.25
    r = allt.r.astype(float).to_numpy()
    eq = 100_000 + np.cumsum(1000 * r)  # fixed 1% of 100k per trade
    dd = (eq - np.maximum.accumulate(np.r_[100_000, eq])[1:]).min()
    streak = cur = 0
    for x in r:
        cur = cur + 1 if x <= 0 else 0
        streak = max(streak, cur)
    print(
        f"combined: {summary(allt)}  {len(allt) / years:.0f} trades/yr  "
        f"profit {1000 * r.sum() / years:,.0f} USD/yr at 1% risk  "
        f"max drawdown {dd:,.0f} USD  longest losing streak {streak}"
    )
    days = allt.assign(d=allt.entry_date.dt.date).groupby("d").symbol.nunique()
    print(f"entry days with 2+ ETFs entering together: {(days > 1).mean():.0%} of entry days")
    yr = allt.assign(y=allt.entry_date.dt.year).groupby("y").r.agg(["size", "sum"])
    print("by year (trades, R):", ", ".join(f"{y} {n}/{s:+.1f}" for y, (n, s) in yr.iterrows()))


if __name__ == "__main__":
    if sys.argv[1] == "insample":
        insample()
    else:
        oos(sys.argv[2:])

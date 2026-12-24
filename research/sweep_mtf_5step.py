"""Research only: family 13 (sweep_mtf) entries with the 5-step exit, in-sample 2020-2023.

Reads the entries the engine already took (reports_family13_sweep_mtf/insample/trades.parquet)
and replays each one on 1m bars with a different exit. Not part of the bot: the execution
contract (CLAUDE.md hard rule 6) allows no partial closes or trailing stops, and this script
does not write to the backtest ledger. In-sample dates only.
"""

from __future__ import annotations

import sys
from datetime import datetime, time
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

RISK = 750.0
SLIP = {"NAS100": 1.0, "US500": 0.25}
TYP = {"NAS100": 1.0, "US500": 0.5}
Z = ZoneInfo("Europe/Prague")


def flatten_utc(day, hold: bool):
    if hold:
        return None
    t = time(21, 0) if day.weekday() == 4 else time(21, 45)
    return pd.Timestamp(datetime.combine(day, t, tzinfo=Z)).tz_convert("UTC")


def replay(tr, bars, mode: str, hold: bool):
    """mode: 'fixed' (2R target, breakeven at 1R) or '5step'. Returns (R, reason, exit_ts)."""
    s = 1.0 if tr.side == "long" else -1.0
    r = RISK / tr.lots
    e_sig = tr.target - s * 2 * r
    stop = e_sig - s * r
    fill = tr.entry_price
    slip, typ = SLIP[tr.symbol], TYP[tr.symbol]
    ts, o, h, l, c, sp = bars
    i = int(np.searchsorted(ts, np.datetime64(tr.entry_ts.tz_convert(None).floor("min")), "right"))
    flat = flatten_utc(tr.date_cest, hold)
    flat64 = None if flat is None else np.datetime64(flat.tz_convert(None))
    left, pnl = 1.0, 0.0
    tp1, tp2 = e_sig + s * r, e_sig + s * 1.25 * r
    got1 = got2 = False
    best = fill
    reason = "data end"

    def px(p, k):  # executable price: longs sell the bid, shorts buy the ask
        return p if s > 0 else p + max(sp[k], typ)

    def take(frac, price):
        nonlocal left, pnl
        pnl += frac * s * (price - fill) / r
        left -= frac

    n = len(ts)
    while i < n:
        if flat64 is not None and ts[i] >= flat64:
            take(left, px(o[i], i))
            reason = "time"
            break
        hi, lo = (h[i], l[i]) if s > 0 else (h[i] + max(sp[i], typ), l[i] + max(sp[i], typ))
        adverse, fav = (lo, hi) if s > 0 else (hi, lo)
        op = px(o[i], i)
        if s * adverse <= s * stop:  # stop first when a bar holds both
            price = min(stop, op) if s > 0 else max(stop, op)
            take(left, price - s * slip)
            reason = "stop" if not got1 else ("breakeven" if not got2 else "trail")
            break
        if mode == "fixed":
            if s * fav >= s * tr.target:
                take(left, tr.target)
                reason = "target"
                break
            if not got1 and s * fav >= s * tp1:
                got1, stop = True, fill
        else:
            if not got1 and s * fav >= s * tp1:
                take(0.5, tp1 if s * op < s * tp1 else op)
                got1, stop = True, e_sig
            if got1 and not got2 and s * fav >= s * tp2:
                take(0.25, tp2 if s * op < s * tp2 else op)
                got2 = True
            best = max(best, fav) if s > 0 else min(best, fav)
            if got2:
                new = max(tp1, best - r) if s > 0 else min(tp1, best + r)
                if s * new > s * stop:
                    stop = new
            close = px(c[i], i)
            if got1 and s * close < s * stop:  # closed beyond the new stop level: market out
                take(left, close - s * slip)
                reason = "market close"
                break
        i += 1
    return pnl, reason, (ts[min(i, n - 1)])


def stats(df, col):
    x = df[col]
    cum = x.cumsum()
    dd = (cum - cum.cummax().clip(lower=0)).min()
    w = x[x > 0]
    lo = x[x <= 0]
    pf = w.sum() / -lo.sum() if lo.sum() else float("inf")
    se = x.std(ddof=1) / np.sqrt(len(x))
    return dict(n=len(x), exp=x.mean(), se=se, win=(x > 0).mean(), pf=pf, total=x.sum(), dd=dd)


def main():
    t = pd.read_parquet("reports_family13_sweep_mtf/insample/trades.parquet")
    data = {}
    for sym in ("NAS100", "US500"):
        b = pd.read_parquet(f"data/bars/{sym}_1m.parquet")
        data[sym] = (
            b.ts_utc.dt.tz_convert(None).to_numpy("datetime64[ns]"),
            b.open.to_numpy(),
            b.high.to_numpy(),
            b.low.to_numpy(),
            b.close.to_numpy(),
            b.spread_mean.fillna(0).to_numpy(),
        )
    variants = [("fixed", False), ("5step", False), ("5step", True)]
    for mode, hold in variants:
        name = f"{mode}{'_hold' if hold else ''}"
        out = [replay(tr, data[tr.symbol], mode, hold) for tr in t.itertuples()]
        t[name] = [x[0] for x in out]
        t[name + "_why"] = [x[1] for x in out]
    t["year"] = t.entry_ts.dt.year
    print(
        "engine (2R target, breakeven, tick fills):",
        {k: round(v, 3) for k, v in stats(t, "r_multiple").items()},
    )
    for mode, hold in variants:
        name = f"{mode}{'_hold' if hold else ''}"
        print(f"\n== {name}")
        print("all   ", {k: round(float(v), 3) for k, v in stats(t, name).items()})
        for key in ("symbol", "side", "year"):
            for g, d in t.groupby(key):
                st = stats(d, name)
                print(
                    f"  {key}={g}: n={st['n']} exp={st['exp']:+.3f} win={st['win']:.1%} total={st['total']:+.1f}R"
                )
        print(
            "  exits:",
            t.groupby(name + "_why")[name].agg(["count", "mean"]).round(3).to_dict("index"),
        )
    t.to_csv(
        sys.argv[1] if len(sys.argv) > 1 else "research/sweep_mtf_5step_trades.csv", index=False
    )


if __name__ == "__main__":
    main()

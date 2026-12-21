"""SPY "dip in an uptrend" entry with the 5-step exits, on daily bars since 1993.

Practice/research tool, not part of the bot. Rules were fixed BEFORE the first run:

Hypothesis: in a long-term uptrend, a sharp two-to-three day drop in SPY is mostly
forced or panicky selling, and it tends to bounce over the next few days. The other
side is short-horizon sellers who need liquidity. Long only (shorting SPY fights the
equity premium, and the opening-range tests lost on the short side).

1. Uptrend: close above the 200-day simple moving average.
2. Dip: 2-day RSI (Wilder) below 10 at the close, OR (second entry, added 2026-12-02
   after its own in-sample and one out-of-sample look) three lower closes in a row.
   Third entry (same date, same process, any trend): close in the bottom 10% of the
   day's high-low range.
3. Entry: buy at the next day's open. One position at a time.
4. 1R = ATR(14) on the signal day. Stop 1R below entry.
5. Exits (the 5 steps): half at +1R then stop to breakeven; a quarter at +1.25R then
   stop to +1R; the rest trails 1R below the highest high until the stop is hit.
   Until 2026-12-15 anything left was also sold at the open after 10 trading days;
   Nico then showed the webinar's five slides and asked to copy them "to the T", and
   they have no time exit, so it was removed (TIME_EXIT_DAYS = None). Tested first:
   1994-2026 average +0.113 R per trade without it against +0.118 R with it.
6. Size = $1,000 risk / 1R (1% of a 100k account; $750 until 2026-12-11, raised at
   Nico's decision). Cost 2 cents per share per side.
7. Fills are pessimistic: a gap through the stop fills at the open; if a day touches
   both the stop and a target, the stop fills first; stop moves apply from the next day.

Parameter values (200, 2, 10, 14, 1.0, 1.25, 10 days) are the textbook round numbers
for this idea and are not to be tuned.

Split: in-sample 1994-2012, out-of-sample 2013 onward. Out-of-sample is meant to be
looked at once, and only if in-sample clears: at least 100 trades, average above
+0.10 R, profit factor above 1.2.

Usage:
  uv run python tools/spy_dip.py fetch
  uv run python tools/spy_dip.py run --split insample
  uv run python tools/spy_dip.py run --split oos
  uv run python tools/spy_dip.py check        # after the 16:00 New York close
  uv run python tools/spy_dip.py check --before 2026-12-11   # morning catch-up of a missed check
  uv run python tools/spy_dip.py --symbol GLD check   # same rules on the gold ETF
  uv run python tools/spy_dip.py forward      # variant A vs wider-stop variant B since 2026-12-02
  uv run python tools/spy_dip.py plan --entry-date 2026-12-10 --fill 730.10 --r 16.12
"""

from __future__ import annotations

import argparse
import json
import urllib.request
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "spy"
# Nico 2026-12-21: "aim for $5,300 risk per trade"; 1000 from 2026-12-11, 750 before
RISK_USD = 5300.0
SYMBOLS = ("SPY", "GLD", "QQQ")  # GLD added 2026-12-02 (dropped 12-04); QQQ added 2026-12-15
# after passing reports/more_trades_etfs.md, same rules, untuned
SYMBOL = "SPY"  # set from --symbol


def _csv() -> Path:
    return DATA / f"{SYMBOL.lower()}_1d_max.csv"


COST = 0.02
SMA_DAYS, RSI_DAYS, RSI_MAX, ATR_DAYS, TP2_R, MAX_DAYS = 200, 2, 10.0, 14, 1.25, 10
# The live rule's time exit: none since 2026-12-15 (the webinar's 5 steps have none).
# MAX_DAYS stays 10 for variant B (simulate_wide) and the disabled FTMO mirror.
TIME_EXIT_DAYS: int | None = None
FORWARD_START = "2026-12-02"  # first entry date of the forward paper comparison
WIDE_STOP_ATR, EXIT_SMA_DAYS = 2.0, 5  # variant B, fixed on 2026-12-02 before any forward trade
SPLITS = {"insample": ("1994-01-01", "2012-12-31"), "oos": ("2013-01-01", "2100-01-01")}


def fetch() -> None:
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{SYMBOL}"
        "?interval=1d&period1=0&period2=4102444800"  # range=max would return monthly bars
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        res = json.load(resp)["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    df = pd.DataFrame(
        {
            "date": pd.to_datetime(res["timestamp"], unit="s", utc=True)
            .tz_convert("America/New_York")
            .date,
            "open": q["open"],
            "high": q["high"],
            "low": q["low"],
            "close": q["close"],
        }
    ).dropna()
    DATA.mkdir(parents=True, exist_ok=True)
    df.to_csv(_csv(), index=False)
    print(f"{SYMBOL} daily bars: {len(df)} ({df.date.iloc[0]} to {df.date.iloc[-1]})")


def load() -> pd.DataFrame:
    df = pd.read_csv(_csv(), parse_dates=["date"])
    df["sma"] = df.close.rolling(SMA_DAYS).mean()
    delta = df.close.diff()
    up = delta.clip(lower=0).ewm(alpha=1 / RSI_DAYS, adjust=False).mean()
    down = (-delta.clip(upper=0)).ewm(alpha=1 / RSI_DAYS, adjust=False).mean()
    df["rsi"] = 100 - 100 / (1 + up / down)
    prev = df.close.shift()
    tr = pd.concat([df.high - df.low, (df.high - prev).abs(), (df.low - prev).abs()], axis=1)
    df["atr"] = tr.max(axis=1).rolling(ATR_DAYS).mean()
    up = df.close > df.sma
    c = df.close
    df["sig_dip"] = up & (df.rsi < RSI_MAX)
    # Second entry, added 2026-12-02: three lower closes in a row in an uptrend.
    df["sig_3down"] = up & (c < c.shift(1)) & (c.shift(1) < c.shift(2)) & (c.shift(2) < c.shift(3))
    # Third entry, added 2026-12-02: close in the bottom 10% of the day's range, any trend.
    rng = (df.high - df.low).where(df.high > df.low)
    df["sig_ibs"] = (((c - df.low) / rng) < 0.10).fillna(False)
    df["signal"] = df.sig_dip | df.sig_3down | df.sig_ibs
    df["sma_exit"] = df.close.rolling(EXIT_SMA_DAYS).mean()
    return df


def simulate(df: pd.DataFrame, start: str, end: str) -> pd.DataFrame:
    rows = []
    i, n = 1, len(df)
    lo, hi = pd.Timestamp(start), pd.Timestamp(end)
    while i < n:
        sig = df.iloc[i - 1]
        day = df.iloc[i]
        if not (sig.signal and lo <= day.date <= hi):
            i += 1
            continue
        r = float(sig.atr)
        entry = float(day.open)
        qty = int(RISK_USD // r)
        stop, tp1, tp2 = entry - r, entry + r, entry + TP2_R * r
        q1, q2 = qty // 2, qty // 4
        left, best = qty, entry
        tp1_done = tp2_done = False
        gross, reasons = 0.0, []
        j = i
        while left and j < n:
            b = df.iloc[j]
            if TIME_EXIT_DAYS is not None and j - i >= TIME_EXIT_DAYS:
                gross += (b.open - entry) * left
                reasons.append("time")
                left = 0
                break
            if b.low <= stop:
                px = min(float(b.open), stop)
                gross += (px - entry) * left
                reasons.append("stop")
                left = 0
                break
            if not tp1_done and b.high >= tp1:
                gross += (max(float(b.open), tp1) - entry) * q1
                left -= q1
                tp1_done = True
                reasons.append("tp1")
            if tp1_done and not tp2_done and b.high >= tp2:
                gross += (max(float(b.open), tp2) - entry) * q2
                left -= q2
                tp2_done = True
                reasons.append("tp2")
            best = max(best, float(b.high))
            if best >= tp2:
                stop = max(entry + r, best - r)
            elif best >= tp1:
                stop = entry
            j += 1
        if left:  # data ended with the trade open
            gross += (float(df.iloc[-1].close) - entry) * left
            reasons.append("open")
        pnl = gross - 2 * COST * qty
        rows.append(
            {
                "signal_date": sig.date.date(),
                "entry_date": day.date.date(),
                "entry": round(entry, 2),
                "r_usd": round(r, 2),
                "qty": qty,
                "days_held": j - i,
                "exits": "+".join(reasons),
                "pnl_usd": round(pnl, 2),
                "r": round(pnl / (qty * r), 3),
            }
        )
        i = j + 1  # one position at a time
    return pd.DataFrame(rows)


def simulate_wide(df: pd.DataFrame, start: str, end: str) -> pd.DataFrame:
    """Variant B: same signal and entry; stop 2 ATR below entry; sell at the first close
    above the 5-day average, or at the close after 10 trading days. 1R = 2 ATR, so the
    share count is halved and the dollar risk matches variant A."""
    rows = []
    i, n = 1, len(df)
    lo, hi = pd.Timestamp(start), pd.Timestamp(end)
    while i < n:
        sig, day = df.iloc[i - 1], df.iloc[i]
        if not (sig.signal and lo <= day.date <= hi):
            i += 1
            continue
        r = WIDE_STOP_ATR * float(sig.atr)
        entry = float(day.open)
        qty = int(RISK_USD // r)
        stop = entry - r
        px, reason, j = None, "open", i
        while j < n:
            b = df.iloc[j]
            if b.low <= stop:
                px, reason = min(float(b.open), stop), "stop"
                break
            if b.close > b.sma_exit:
                px, reason = float(b.close), "close>sma5"
                break
            if j - i >= MAX_DAYS:
                px, reason = float(b.close), "time"
                break
            j += 1
        if px is None:
            px, j = float(df.iloc[-1].close), n - 1
        pnl = (px - entry) * qty - 2 * COST * qty
        rows.append(
            {
                "signal_date": sig.date.date(),
                "entry_date": day.date.date(),
                "entry": round(entry, 2),
                "r_usd": round(r, 2),
                "qty": qty,
                "days_held": j - i,
                "exits": reason,
                "pnl_usd": round(pnl, 2),
                "r": round(pnl / (qty * r), 3),
            }
        )
        i = j + 1
    return pd.DataFrame(rows)


def forward() -> None:
    """Forward comparison since FORWARD_START, recomputed from daily data each time."""
    fetch()
    df = load()
    a = simulate(df, FORWARD_START, "2100-01-01").assign(variant="A 5-step, 1 ATR stop")
    b = simulate_wide(df, FORWARD_START, "2100-01-01").assign(variant="B close>SMA5, 2 ATR")
    out = pd.concat([a, b], ignore_index=True)
    suffix = "" if SYMBOL == "SPY" else f"_{SYMBOL.lower()}"
    path = ROOT / "tradingview" / f"dip_forward_compare{suffix}.csv"
    out.to_csv(path, index=False)
    print(
        f"{SYMBOL} forward comparison since {FORWARD_START} (rows marked 'open' are still running)"
    )
    for name, t in (("A", a), ("B", b)):
        if t.empty:
            print(f"  {name}: no trades yet")
        else:
            print(
                f"  {name}: trades {len(t)}  net {t.pnl_usd.sum():+.2f} USD"
                f"  avg {t.r.mean():+.3f} R"
            )
    print(f"file: {path}")


def run(split: str) -> None:
    df = load()
    start, end = SPLITS[split]
    t = simulate(df, start, end)
    path = ROOT / "tradingview" / f"spy_dip_{split}.csv"
    t.to_csv(path, index=False)
    if t.empty:
        print("no trades")
        return
    wins, losses = t[t.pnl_usd > 0], t[t.pnl_usd <= 0]
    pf = wins.pnl_usd.sum() / -losses.pnl_usd.sum() if len(losses) else float("inf")
    eq = t.pnl_usd.cumsum()
    print(f"{split}: {t.entry_date.iloc[0]} to {t.entry_date.iloc[-1]}")
    print(f"trades {len(t)}  net {t.pnl_usd.sum():+.0f} USD  avg {t.r.mean():+.3f} R")
    print(f"win rate {len(wins) / len(t):.1%}  profit factor {pf:.2f}")
    print(f"avg win {wins.r.mean():+.2f} R  avg loss {losses.r.mean():+.2f} R")
    print(
        f"worst drawdown {(eq - eq.cummax()).min():.0f} USD  avg days held {t.days_held.mean():.1f}"
    )
    print(t.exits.value_counts().to_string())
    yearly = (
        t.assign(year=pd.to_datetime(t.entry_date).dt.year).groupby("year").r.agg(["size", "sum"])
    )
    print(f"losing years: {(yearly['sum'] < 0).sum()} of {len(yearly)}")
    print(f"journal: {path}")


def check(before: str | None = None) -> None:
    """Refresh the data and say whether the latest close is a buy signal.

    ``before`` (YYYY-MM-DD) ignores bars on or after that date: the morning catch-up
    for a missed close check, when today's unfinished bar is already in the data.
    """
    fetch()
    df = load()
    if before:
        df = df[df.date < pd.Timestamp(before)]
    last = df.iloc[-1]
    print(
        f"{SYMBOL} latest bar {last.date.date()}: close {last.close:.2f}  200D SMA {last.sma:.2f}"
    )
    print(f"2-day RSI {last.rsi:.1f}  ATR(14) {last.atr:.2f}")
    if not last.signal:
        why = "no dip, no three lower closes in an uptrend, no close in the bottom 10% of the range"
        print(f"{SYMBOL}: NO SIGNAL ({why}). Nothing to place.")
        return
    r = float(last.atr)
    qty = int(RISK_USD // r)
    print(f"{SYMBOL}: SIGNAL: buy {qty} {SYMBOL} at the next open (market order).")
    print(f"From the fill price: stop -{r:.2f}, sell {qty // 2} at +{r:.2f},")
    print(f"sell {qty // 4} at +{TP2_R * r:.2f}, trail the rest {r:.2f} below the high,")
    print("no time exit: the last quarter stays until its trailing stop is hit.")


def plan(entry_date: str, fill: float, r: float) -> None:
    """Morning management of an open trade: levels and where the stop belongs."""
    fetch()
    df = load()
    today = pd.Timestamp.now(tz="America/New_York").normalize().tz_localize(None)
    held = df[(df.date >= pd.Timestamp(entry_date)) & (df.date < today)]
    qty = int(RISK_USD // r)
    tp1, tp2 = fill + r, fill + TP2_R * r
    print(f"qty {qty}: sell {qty // 2} at tp1 {tp1:.2f}, sell {qty // 4} at tp2 {tp2:.2f}")
    print(f"initial stop {fill - r:.2f}")
    best = max(fill, float(held.high.max())) if len(held) else fill
    if best >= tp2:
        stop, stage = (
            max(fill + r, best - r),
            "after tp2: locked at +1R or trailing 1R below the high",
        )
    elif best >= tp1:
        stop, stage = fill, "after tp1: breakeven"
    else:
        stop, stage = fill - r, "no target reached yet: initial stop"
    print(f"completed days held {len(held)}  highest high {best:.2f}")
    print(f"STOP SHOULD BE {stop:.2f} ({stage})")
    if TIME_EXIT_DAYS is not None and len(held) >= TIME_EXIT_DAYS:
        print("TIME EXIT DUE: sell everything left at market now and cancel working orders.")
    elif TIME_EXIT_DAYS is not None:
        print(f"time exit in {TIME_EXIT_DAYS - len(held)} more trading day(s)")
    else:
        print("no time exit: hold until the stop is hit")


def main() -> None:
    global SYMBOL
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--symbol", choices=SYMBOLS, default="SPY")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("fetch")
    rp = sub.add_parser("run")
    rp.add_argument("--split", choices=sorted(SPLITS), required=True)
    ck = sub.add_parser("check")
    ck.add_argument("--before", help="YYYY-MM-DD: use only bars before this date")
    sub.add_parser("forward")
    pl = sub.add_parser("plan")
    pl.add_argument("--entry-date", required=True)
    pl.add_argument("--fill", type=float, required=True)
    pl.add_argument("--r", type=float, required=True)
    args = ap.parse_args()
    SYMBOL = args.symbol
    if args.cmd == "fetch":
        fetch()
    elif args.cmd == "check":
        check(args.before)
    elif args.cmd == "forward":
        forward()
    elif args.cmd == "plan":
        plan(args.entry_date, args.fill, args.r)
    else:
        run(args.split)


if __name__ == "__main__":
    main()

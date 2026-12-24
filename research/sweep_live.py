"""Research only: live watcher for the sweep_mtf entry on SPY/QQQ 1m bars (paper trading).

Not part of the bot and never places an order: it prints one JSON line and exits, and the
operator (Claude in the desktop app) acts on TradingView Paper Trading.

  watch   wait for the next entry signal today             -> {"event": "signal", ...}
  manage  wait for the next 5-step event on an open trade  -> {"event": "tp1" | "tp2" | "trail"
          | "close_beyond_stop" | "stopped" | "flat" | ...}

Bars are Yahoo 1m bars (pre-market included). Only completed minutes are used. Levels come
from the pre-market (04:00-09:30 New York, split at 07:00) and the previous cash session.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from ftmo_bot.config import load_strategy
from ftmo_bot.strategy.base import Bar
from ftmo_bot.strategy.sweep_mtf import SweepMtf

NY = ZoneInfo("America/New_York")
SYMBOLS = ("SPY", "QQQ")
HERE = Path(__file__).resolve().parent


def params():
    t = (HERE.parent / "config" / "strategy.yaml").read_text(encoding="utf-8")
    a = '  NAS100:\n    range:   {start: "00:00", end: "15:30"}'
    b = '  US500:\n    range:   {start: "00:00", end: "15:30"}'
    assert a in t and b in t and 'asia_end: "08:00"' in t, "strategy.yaml layout changed"
    t = t.replace(a, '  SPY:\n    range:   {start: "10:00", end: "15:30"}')
    t = t.replace(b, '  QQQ:\n    range:   {start: "10:00", end: "15:30"}')
    t = t.replace('asia_end: "08:00"', 'asia_end: "13:00"').replace("[NAS100, US500]", "[SPY, QQQ]")
    out = HERE / "_strategy_spy_qqq.yaml"
    out.write_text(t, encoding="utf-8")
    return load_strategy(out)


def fetch(sym: str) -> pd.DataFrame:
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
        "?interval=1m&range=5d&includePrePost=true"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        res = json.load(resp)["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    df = pd.DataFrame(
        {"ts_utc": pd.to_datetime(res["timestamp"], unit="s", utc=True)}
        | {c: q[c] for c in ("open", "high", "low", "close")}
    ).dropna()
    return df[df.ts_utc.dt.second == 0]


def load(sym: str, csv_dir: str | None, now: datetime) -> pd.DataFrame:
    df = (
        pd.read_csv(Path(csv_dir) / f"{sym}_1m.csv", parse_dates=["ts_utc"])
        if csv_dir
        else fetch(sym)
    )
    df = df[df.ts_utc.dt.second == 0]
    return df[df.ts_utc + pd.Timedelta(minutes=1) <= now]  # completed minutes only


def signals_today(p, sym: str, df: pd.DataFrame, today) -> list[dict]:
    strat = SweepMtf(p)
    out = []
    for r in df.itertuples():
        sig = strat.on_bar(
            Bar(sym, r.ts_utc.to_pydatetime(), r.open, r.high, r.low, r.close, 1), []
        )
        if sig is not None and r.ts_utc.tz_convert(NY).date() == today:
            out.append(
                dict(
                    event="signal",
                    symbol=sym,
                    side=sig.side,
                    signal_bar_close_ny=(r.ts_utc + pd.Timedelta(minutes=1))
                    .tz_convert(NY)
                    .strftime("%Y-%m-%d %H:%M"),
                    entry=round(sig.entry, 2),
                    stop=round(sig.stop, 2),
                    r=round(abs(sig.entry - sig.stop), 2),
                )
            )
    return out


def watch(a) -> int:
    p = params()
    while True:
        now = pd.Timestamp(a.asof, tz=NY) if a.asof else pd.Timestamp.now(tz=NY)
        if now.strftime("%H:%M") >= a.last_entry:
            print(json.dumps(dict(event="no_signal", at=str(now))))
            return 0
        for sym in a.symbols.split(","):
            try:
                df = load(sym, a.csv, now)
            except Exception as e:
                print(f"poll failed {sym}: {e}", file=sys.stderr)
                continue
            for s in signals_today(p, sym, df, now.date()):
                age = now - pd.Timestamp(s["signal_bar_close_ny"], tz=NY)
                if age <= pd.Timedelta(minutes=a.max_age):
                    last = df.iloc[-1]
                    s["last_close"] = round(float(last.close), 2)
                    s["age_min"] = round(age.total_seconds() / 60, 1)
                    print(json.dumps(s))
                    return 0
        if a.asof:
            print(json.dumps(dict(event="nothing_at", at=a.asof)))
            return 0
        time.sleep(a.poll)


def manage(a) -> int:
    s = 1.0 if a.side == "long" else -1.0
    tp1, tp2 = a.entry + s * a.r, a.entry + s * 1.25 * a.r
    since = pd.Timestamp(a.since, tz=NY)
    while True:
        now = pd.Timestamp(a.asof, tz=NY) if a.asof else pd.Timestamp.now(tz=NY)
        try:
            df = load(a.symbol, a.csv, now)
        except Exception as e:
            print(f"poll failed: {e}", file=sys.stderr)
            time.sleep(a.poll)
            continue
        d = df[df.ts_utc >= since.tz_convert("UTC")]
        ev = None
        if len(d):
            best = float(d.high.max() if s > 0 else d.low.min())
            last = d.iloc[-1]
            adverse = float(d.low.min() if s > 0 else d.high.max())
            base = dict(
                symbol=a.symbol,
                best=round(best, 2),
                last_close=round(float(last.close), 2),
                at=str(now),
            )
            if s * adverse <= s * a.stop:
                ev = dict(event="stopped", stop=a.stop, **base)
            elif a.stage == 0 and s * best >= s * tp1:
                ev = dict(event="tp1", new_stop=a.entry, **base)
            elif a.stage == 1 and s * best >= s * tp2:
                ev = dict(
                    event="tp2",
                    new_stop=round(max(tp1, best - a.r) if s > 0 else min(tp1, best + a.r), 2),
                    **base,
                )
            elif a.stage == 2:
                new = max(tp1, best - a.r) if s > 0 else min(tp1, best + a.r)
                if s * (new - a.stop) >= a.trail_step * a.r:
                    ev = dict(event="trail", new_stop=round(new, 2), **base)
            if ev is None and a.stage >= 1 and s * float(last.close) < s * a.stop:
                ev = dict(event="close_beyond_stop", **base)
        if ev is None and now.strftime("%H:%M") >= a.flat:
            ev = dict(event="flat", at=str(now))
        if ev is not None:
            print(json.dumps(ev))
            return 0
        if a.asof:
            print(json.dumps(dict(event="nothing_at", at=a.asof)))
            return 0
        time.sleep(a.poll)


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("watch")
    w.add_argument("--symbols", default=",".join(SYMBOLS))
    w.add_argument("--last-entry", default="15:30", help="New York HH:MM; stop watching then")
    w.add_argument(
        "--max-age", type=float, default=3.0, help="ignore signals older than this many minutes"
    )
    m = sub.add_parser("manage")
    m.add_argument("--symbol", required=True)
    m.add_argument("--side", required=True, choices=["long", "short"])
    m.add_argument(
        "--entry", type=float, required=True, help="signal entry price (levels are built on it)"
    )
    m.add_argument("--stop", type=float, required=True, help="the stop now working")
    m.add_argument("--r", type=float, required=True)
    m.add_argument(
        "--stage",
        type=int,
        required=True,
        choices=[0, 1, 2],
        help="0 open, 1 after tp1, 2 after tp2",
    )
    m.add_argument(
        "--since", required=True, help="New York 'YYYY-MM-DD HH:MM': first minute to look at"
    )
    m.add_argument("--flat", default="15:45")
    m.add_argument(
        "--trail-step", type=float, default=0.25, help="report a trail move once it is this many R"
    )
    for q in (w, m):
        q.add_argument("--poll", type=float, default=20.0)
        q.add_argument("--csv", help="directory of saved <SYM>_1m.csv files (testing)")
        q.add_argument(
            "--asof",
            help="New York 'YYYY-MM-DD HH:MM' (testing): act as if it were this time, once",
        )
    a = ap.parse_args()
    return watch(a) if a.cmd == "watch" else manage(a)


if __name__ == "__main__":
    sys.exit(main())

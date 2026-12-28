"""Backtest of research/tjr/rules.py on 1-minute bid bars with recorded spreads (research only).

    uv run python research/tjr/backtest.py --bars data/bars --split insample

Not part of the bot: hard rule 6 in CLAUDE.md allows no partial closes, so staged exits cannot run
through the bot's engine. This script does not touch reports/ledger.jsonl; it keeps its own record
in runs.jsonl. It places no orders.

Fills are pessimistic: a signal enters at the next bar's open plus spread and slippage; a bar that
holds both the stop and a target counts as the stop; stops and timed exits pay slippage; targets
fill at the touch. Shorts are stopped and paid at the ask (bid + spread).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime, time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tjr.rules import NY, Bar, Params, Signal, TjrSweep

SYMBOLS = ("NAS100", "US500")
# Same splits as config/strategy.yaml. 2026 is the holdout and has no option here on purpose.
SPLITS = {
    "insample": (date(2020, 1, 1), date(2023, 12, 31)),
    "oos": (date(2024, 1, 1), date(2025, 12, 31)),
}
RISK_FRACTION = 0.0075  # config/strategy.yaml risk_per_trade_pct


@dataclass(frozen=True)
class Costs:
    """Points. Floors and slippage are the bot's own (config/ftmo_2step.yaml on the PC)."""

    spread_floor: dict[str, float]
    slippage: dict[str, float]
    spread_mult: float = 1.0
    slip_mult: float = 1.0


BASE = Costs({"NAS100": 1.0, "US500": 0.5}, {"NAS100": 1.0, "US500": 0.25})
COSTS = {
    "base": BASE,
    "none": replace(BASE, spread_mult=0.0, slip_mult=0.0),
    "stress": replace(BASE, spread_mult=1.5, slip_mult=2.0),
}

_P = Params()
VARIANTS: dict[str, tuple[Params, str]] = {
    "V1_primary": (_P, "staged"),
    "V2_bias_rr15": (replace(_P, use_bias=True, min_first_target_r=1.5), "staged"),
    "V3_sweep_stop": (replace(_P, stop_at="sweep"), "staged"),
    "V4_all_session": (replace(_P, entry_cutoff=time(15, 0)), "staged"),
    "V5_fixed_2r": (_P, "fixed2r"),
    "V6_1m_retrace": (replace(_P, retrace="one_minute"), "staged"),
}


@dataclass
class Series:
    """One index as arrays, sorted by time."""

    ts: np.ndarray  # datetime64[ns], UTC, bar open
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    spread: np.ndarray


def load(bars_dir: Path, split: str) -> dict[str, Series]:
    """Read only the split's dates, so an in-sample run cannot see later data."""
    start, end = SPLITS[split]
    lo = pd.Timestamp(start, tz="UTC") - pd.Timedelta(days=10)  # warm-up for 4H swings
    hi = pd.Timestamp(end, tz="UTC") + pd.Timedelta(days=1)
    out = {}
    for sym in SYMBOLS:
        df = pd.read_parquet(
            bars_dir / f"{sym}_1m.parquet", filters=[("ts_utc", ">=", lo), ("ts_utc", "<", hi)]
        )
        if df.empty or df.ts_utc.iloc[-1].date() < date(end.year, end.month, 20):
            raise SystemExit(f"{sym}: bars do not cover the {split} split")
        out[sym] = to_series(df)
    return out


def to_series(df: pd.DataFrame) -> Series:
    df = df.sort_values("ts_utc")
    return Series(
        df.ts_utc.dt.tz_convert(None).to_numpy("datetime64[ns]"),
        *(df[c].to_numpy(float) for c in ("open", "high", "low", "close")),
        df.spread_mean.fillna(0.0).to_numpy(float),
    )


def good_days(data: dict[str, Series], max_gap_minutes: int = 5) -> set[date]:
    """Days on which both indexes have 09:30-16:00 New York without a hole over 5 minutes.

    Early closes fail this and are not traded.
    """
    ok: list[set[date]] = []
    for s in data.values():
        local = pd.DatetimeIndex(s.ts, tz="UTC").tz_convert(NY)
        mod = np.asarray(local.hour * 60 + local.minute)
        mask = (mod >= 570) & (mod < 960)
        days = np.asarray(local.date)[mask]
        good = set()
        for day, g in pd.Series(mod[mask]).groupby(days):
            edges = np.concatenate([[569], g.to_numpy(), [960]])
            if np.diff(edges).max() <= max_gap_minutes + 1:
                good.add(day)
        ok.append(good)
    return set.intersection(*ok)


def merged(data: dict[str, Series]) -> Iterator[Bar]:
    """Bars of both indexes in time order; NAS100 first within a minute."""
    frames = [
        pd.DataFrame({"ts": s.ts, "o": s.open, "h": s.high, "l": s.low, "c": s.close, "k": k})
        for k, s in enumerate(data.values())
    ]
    names = list(data)
    df = pd.concat(frames).sort_values(["ts", "k"], kind="stable")
    stamps = pd.DatetimeIndex(df.ts, tz="UTC").to_pydatetime()
    cols = (df[c].tolist() for c in ("o", "h", "l", "c", "k"))
    for ts, o, h, lo, c, k in zip(stamps, *cols, strict=True):
        yield Bar(names[k], ts, o, h, lo, c)


def signals(
    data: dict[str, Series], params: Params, start: date, days: set[date]
) -> tuple[list[Signal], int]:
    """All signals from ``start`` on, and how many fell on days with bad data."""
    strat = TjrSweep(params)
    found = [sig for b in merged(data) if (sig := strat.on_bar(b)) is not None]
    found = [x for x in found if x.ts.astimezone(NY).date() >= start]
    kept = [x for x in found if x.ts.astimezone(NY).date() in days]
    return kept, len(found) - len(kept)


def simulate(
    sig: Signal, s: Series, costs: Costs, exit_mode: str, target_first: bool = False
) -> dict[str, object] | None:
    """Fill one signal. Returns the trade, or None if no bar follows in time.

    ``target_first`` flips the only ambiguity 1-minute bars leave (which came first inside a bar);
    it exists to measure how much that assumption is worth, not to report results with.
    """
    long = sig.side == "long"
    d = 1.0 if long else -1.0
    floor = costs.spread_floor[sig.symbol]
    slip = costs.slippage[sig.symbol] * costs.slip_mult
    i = int(np.searchsorted(s.ts, _np(sig.ts)))
    last = int(np.searchsorted(s.ts, _np(sig.exit_by)))  # first bar at or after the flat time
    if i >= len(s.ts) or i >= last or s.ts[i] > _np(sig.enter_by):
        return None
    risk = abs(sig.entry - sig.stop)

    def offset(k: int) -> float:  # what a short pays on top of the bid, a long on entry
        return max(float(s.spread[k]), floor) * costs.spread_mult

    fill = s.open[i] + offset(i) + slip if long else s.open[i] - slip
    if exit_mode == "fixed2r":
        targets, move_at = [sig.entry + 2 * d * risk], sig.entry + d * risk
    else:
        targets, move_at = list(sig.targets), sig.targets[0]
    part, left, pnl = 1.0 / len(targets), 1.0, 0.0
    stop, moved, both, hits = sig.stop, False, 0, 0
    reason, k = "time", i
    while True:
        if k >= last or k >= len(s.ts):
            j = min(k, len(s.ts) - 1)
            px = s.open[j] if long else s.open[j] + offset(j)
            pnl += left * d * (px - d * slip - fill)
            break
        extra = 0.0 if long else offset(k)
        op, hi, lo = s.open[k] + extra, s.high[k] + extra, s.low[k] + extra
        adverse, best = (lo, hi) if long else (hi, lo)
        stopped = d * adverse <= d * stop
        reached = d * best >= d * targets[0]
        both += stopped and reached
        if stopped and not (target_first and reached):
            px = min(stop, op) if long else max(stop, op)
            pnl += left * d * (px - d * slip - fill)
            reason = "breakeven" if moved else "stop"
            break
        while targets and d * best >= d * targets[0]:
            pnl += part * d * (targets.pop(0) - fill)
            left -= part
            hits += 1
        if not targets:
            reason = "target"
            break
        if not moved and d * best >= d * move_at:
            stop, moved = fill, True
        k += 1
    return {
        "symbol": sig.symbol,
        "side": sig.side,
        "signal_ts": sig.ts,
        "day": sig.ts.astimezone(NY).date(),
        "entry_ref": sig.entry,
        "fill": fill,
        "stop": sig.stop,
        "targets": "|".join(f"{t:.2f}" for t in sig.targets),
        "swept": sig.swept,
        "risk_points": risk,
        "stop_pct": risk / sig.entry * 100,
        "r": pnl / risk,
        "reason": reason,
        "targets_hit": hits,
        "minutes": k - i,
        "ambiguous_bars": both,
    }


def _np(ts: datetime) -> np.datetime64:
    return np.datetime64(ts.astimezone(UTC).replace(tzinfo=None), "ns")


def max_drawdown(r: np.ndarray) -> float:
    """Largest fall of the running total from its high (or from zero), in R."""
    eq = np.concatenate([[0.0], np.cumsum(r)])
    return float((np.maximum.accumulate(eq) - eq).max())


def summary(t: pd.DataFrame, draws: int = 10_000) -> dict[str, float]:
    if t.empty:
        return {"trades": 0}
    r = t.r.to_numpy(float)
    wins, losses = r[r > 0].sum(), -r[r <= 0].sum()
    # resample whole weeks, so neighbouring trades stay together
    iso = pd.to_datetime(t.day).dt.strftime("%G-%V")
    g = t.groupby(iso.to_numpy()).r
    sums, counts = g.sum().to_numpy(), g.size().to_numpy()
    pick = np.random.default_rng(7).integers(0, len(sums), (draws, len(sums)))
    means = sums[pick].sum(1) / counts[pick].sum(1)
    dd = max_drawdown(r)
    return {
        "trades": len(r),
        "expectancy_r": float(r.mean()),
        "ci95_low": float(np.quantile(means, 0.025)),
        "ci95_high": float(np.quantile(means, 0.975)),
        "win_rate": float((r > 0).mean()),
        "profit_factor": float(wins / losses) if losses else float("inf"),
        "total_r": float(r.sum()),
        "max_dd_r": dd,
        "max_dd_pct": dd * RISK_FRACTION * 100,
    }


def run(bars_dir: Path, split: str, out: Path) -> dict[str, object]:
    data = load(bars_dir, split)
    days = good_days(data)
    start, end = SPLITS[split]
    traded_days = {d for d in days if start <= d <= end}
    result: dict[str, object] = {
        "split": split,
        "start": str(start),
        "end": str(end),
        "usable_days": len(traded_days),
        "weekdays": int(np.busday_count(start, np.datetime64(end) + 1)),
        "variants": {},
    }
    out.mkdir(parents=True, exist_ok=True)
    cache: dict[Params, tuple[list[Signal], int]] = {}
    for name, (params, exit_mode) in VARIANTS.items():
        if params not in cache:
            cache[params] = signals(data, params, start, days)
        sigs, dropped = cache[params]
        block: dict[str, object] = {"signals_on_bad_days": dropped}
        for label, cost in COSTS.items():
            rows = [simulate(x, data[x.symbol], cost, exit_mode) for x in sigs]
            t = pd.DataFrame([x for x in rows if x is not None])
            block[label] = summary(t)
            if label == "base":
                block["breakdown"] = breakdown(t)
                t.to_csv(out / f"{split}_{name}.csv", index=False, float_format="%.5f")
        flipped = [simulate(x, data[x.symbol], BASE, exit_mode, True) for x in sigs]
        block["target_first"] = summary(pd.DataFrame([x for x in flipped if x is not None]))
        result["variants"][name] = block  # type: ignore[index]
        print(name, json.dumps(block["base"]), flush=True)
    (out / f"{split}_summary.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    with (out / "runs.jsonl").open("a", encoding="utf-8") as f:
        stamp = datetime.now(UTC).isoformat(timespec="seconds")
        row = {"ts_utc": stamp, "split": split, "variants": len(VARIANTS)}
        row["params"] = json.loads(json.dumps(asdict(_P), default=str))
        f.write(json.dumps(row) + "\n")
    return result


def breakdown(t: pd.DataFrame) -> dict[str, dict[str, list[float]]]:
    """Trades and mean R by group. Descriptive only: no rule may be picked from it."""
    if t.empty:
        return {}
    keys = {
        "year": pd.to_datetime(t.day).dt.year.astype(str),
        "symbol": t.symbol,
        "side": t.side,
        "reason": t.reason,
        "stop_at_least_0.3pct": (t.stop_pct >= 0.3).astype(str),
    }
    return {
        k: {str(g): [len(x), round(float(x.mean()), 4)] for g, x in t.r.groupby(v)}
        for k, v in keys.items()
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bars", type=Path, default=Path("data/bars"))
    ap.add_argument("--split", choices=list(SPLITS), default="insample")
    ap.add_argument("--out", type=Path, default=Path("research/tjr/results"))
    a = ap.parse_args()
    if a.split == "oos":
        gate = a.out / "insample_summary.json"
        if not gate.exists():
            raise SystemExit("run the in-sample split first")
        base = json.loads(gate.read_text(encoding="utf-8"))["variants"]["V1_primary"]["base"]
        if base["trades"] < 100 or base["expectancy_r"] <= 0:
            raise SystemExit("in-sample screen failed: out-of-sample stays closed (RULES.md)")
        if (a.out / "oos_summary.json").exists():
            raise SystemExit("out-of-sample was already used once")
    run(a.bars, a.split, a.out)


if __name__ == "__main__":
    main()

"""FTMO scorecard for the SPY paper routine: results and process, no trading.

Practice/research tool, not part of the bot. It reads the files the scheduled tasks
write and judges the LIVE TradingView Paper Trading trades as if they were a 100k FTMO
2-Step challenge that started on the routine's first forward day (spy_dip.FORWARD_START):

  profit target 10%, max daily loss 5%, max total loss 10% (config/ftmo_2step.yaml).

The breach and target checks are the bot's own ``ftmo_rules.should_halt`` and
``ftmo_rules.target_reached`` with the FTMO limits, so "pass" means here what it means
in the backtest and live. Replay practice trades are tallied separately and never count.

It changes no rule and places no order. "Better over time" is measured two ways:
process (did the runs happen, on time) and execution (live result against the rule's
own list for the same trades). A losing stretch is not by itself a reason to change a
rule; see the ANALYSIS rows in the journal.

Limits of the daily-loss figure: the journal has one row per trade, so a trade's whole
result is booked on its final exit day, and an open trade is shown at its worst case
(stopped at the current stop, no gap).

Usage:
  uv run python tools/paper_scorecard.py                  # print and save the scorecard
  uv run python tools/paper_scorecard.py stamp --task open-orders   # log that a run started
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import spy_dip as rules  # noqa: E402

from ftmo_bot.config import ftmo_limits, load_profile, load_strategy  # noqa: E402
from ftmo_bot.risk import ftmo_rules  # noqa: E402

TV = ROOT / "tradingview"
JOURNAL = TV / "paper_journal.csv"
REPLAY_LOG = TV / "replay_log.csv"  # replay practice rows only (Nico, 2026-12-15)
CHECK_LOG = TV / "dip_check_log.csv"
FORWARD = TV / "dip_forward_compare.csv"
OPEN_TRADE = TV / "dip_open_trade.json"
RUN_LOG = TV / "run_log.csv"
REGIME_LOG = TV / "regime_log.csv"  # written by tools/regime_log.py; readings only
REGIME_DAYS = 60
OUT = TV / "scorecard.txt"
NY = ZoneInfo("America/New_York")
SYMBOL = "AMEX:SPY"
# QQQ added to the live paper routine 2026-12-15 (Nico: "Yes"); same rules and risk.
LIVE = {
    "AMEX:SPY": TV / "dip_forward_compare.csv",
    "NASDAQ:QQQ": TV / "dip_forward_compare_qqq.csv",
}
LIVE_FROM = {"NASDAQ:QQQ": "2026-12-16"}  # first morning QQQ can be traded live
OPEN_TRADES = {"AMEX:SPY": OPEN_TRADE, "NASDAQ:QQQ": TV / "dip_open_trade_qqq.json"}
TASKS = ("open-orders", "daily-check", "weekly-review")
# On time: the morning run inside the entry window, the check after the close.
ENTRY_WINDOW = (time(9, 30), time(11, 0))
CHECK_FROM = time(16, 0)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def stamp(task: str) -> None:
    now = datetime.now(NY)
    new = not RUN_LOG.exists()
    with RUN_LOG.open("a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["date_ny", "time_ny", "weekday", "task"])
        w.writerow([now.date(), now.strftime("%H:%M"), now.strftime("%a"), task])
    print(f"run stamped: {task} {now:%Y-%m-%d %H:%M} New York")


def rule_list(forward: Path = FORWARD) -> pd.DataFrame:
    """Variant A of the forward comparison: the rule's own trades since the forward start."""
    cols = ["entry_date", "exits", "pnl_usd"]
    if not forward.exists():
        return pd.DataFrame(columns=cols)
    fw = pd.read_csv(forward, dtype=str)
    if "entry_date" not in fw.columns:  # written with no trades yet
        return pd.DataFrame(columns=cols)
    return fw[fw.variant.str.startswith("A")][cols]


def live_trades() -> pd.DataFrame:
    """Finished live paper trades (SPY, and QQQ from 2026-12-15) since the forward start."""
    j = pd.read_csv(JOURNAL, dtype=str).fillna("")
    j = j[j.symbol.isin(list(LIVE)) & (j.pnl_usd != "") & ~j.setup.str.startswith("REPLAY")]
    j = j[j.date >= rules.FORWARD_START].copy()
    j["pnl"] = j.pnl_usd.astype(float)
    j["r"] = pd.to_numeric(j.r_multiple, errors="coerce")
    found = j.exit_time_ny.str.extract(f"({_DATE.pattern})")[0]
    j["exit_date"] = found.fillna(j.date)
    rule_entries = {(sym, d) for sym, fw in LIVE.items() for d in rule_list(fw).entry_date}
    text = (j.setup + " " + j.notes).str.lower()
    listed = pd.Series(
        [(s, d) in rule_entries for s, d in zip(j.symbol, j.date, strict=True)], index=j.index
    )
    j["off_rule"] = text.str.contains("off-rule") | ~listed
    return j.sort_values("exit_date").reset_index(drop=True)


def replay_trades() -> pd.DataFrame:
    if not REPLAY_LOG.exists():
        return pd.DataFrame(columns=["pnl", "r"])
    j = pd.read_csv(REPLAY_LOG, dtype=str).fillna("")
    j = j[(j.symbol == SYMBOL) & j.setup.str.startswith("REPLAY") & (j.pnl_usd != "")].copy()
    j["pnl"] = j.pnl_usd.astype(float)
    j["r"] = pd.to_numeric(j.r_multiple, errors="coerce")
    return j


def weekdays(start: date, end: date) -> list[date]:
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def ftmo_section(t: pd.DataFrame, lines: list[str]) -> None:
    profile = load_profile()
    limits = ftmo_limits(profile, load_strategy())
    start = profile.initial_balance
    target_pct = profile.phases[0].profit_target_pct
    equity, worst_day, low_equity = start, 0.0, start
    breach: str | None = None
    for day, pnl in t.groupby("exit_date").pnl.sum().items():
        state = ftmo_rules.AccountState(
            now_utc=datetime.combine(date.fromisoformat(str(day)), time(21), tzinfo=UTC),
            equity=equity + pnl,
            day_baseline=equity,
            overall_reference=start,
        )
        halt = ftmo_rules.should_halt(state, limits)
        if halt and breach is None:
            breach = f"{day}: {halt.reason}"
        worst_day = min(worst_day, pnl)
        equity += pnl
        low_equity = min(low_equity, equity)
    profit = equity - start
    target = start * target_pct
    days = t.date.nunique()
    lines += [
        f"FTMO VIEW (notional {start:,.0f} USD challenge from {rules.FORWARD_START},"
        " live Paper Trading trades only)",
        f"  equity            {equity:>12,.2f}   profit {profit:+,.2f} ({profit / start:+.2%})",
        f"  profit target     {target:>12,.2f}   reached {max(profit, 0) / target:.0%},"
        f" {target - profit:,.2f} to go",
        f"  worst day         {worst_day:>12,.2f}   limit -{limits.daily_loss_limit:,.2f}"
        f" ({abs(worst_day) / limits.daily_loss_limit:.0%} of it used)",
        f"  lowest equity     {low_equity:>12,.2f}   floor {start - limits.overall_loss_limit:,.2f}"
        f" ({(start - low_equity) / limits.overall_loss_limit:.0%} of the room used)",
        f"  trading days      {days:>12}   minimum {profile.min_trading_days}",
    ]
    if OPEN_TRADE.exists():
        o = json.loads(OPEN_TRADE.read_text())
        risk = o["qty"] * (o["fill"] - o["stop"])
        lines.append(
            f"  open trade        {o['qty']} SPY from {o['fill']} (entered {o['entry_date']}),"
            f" stop {o['stop']}: {-risk:+,.2f} if stopped (state file; not yet in the figures)"
        )
    if breach:
        verdict = f"FAILED: limit breached on {breach}"
    elif ftmo_rules.target_reached(equity, start, target_pct):
        ok = days >= profile.min_trading_days
        verdict = "PASSED phase 1" if ok else "target reached, trading days still short"
    else:
        verdict = "IN PROGRESS: no limit breached, target not reached"
    lines += [f"  verdict           {verdict}", ""]


def results_section(t: pd.DataFrame, lines: list[str]) -> None:
    lines.append("LIVE TRADES")
    if t.empty:
        lines += ["  none finished and journalled yet", ""]
        return
    for name, g in (("rule", t[~t.off_rule]), ("off-rule", t[t.off_rule])):
        if g.empty:
            lines.append(f"  {name:<9} none")
            continue
        wins = int((g.pnl > 0).sum())
        lines.append(
            f"  {name:<9} trades {len(g)}  wins {wins}  net {g.pnl.sum():+,.2f} USD"
            f"  avg {g.r.mean():+.3f} R"
        )
    # Execution: the same rule trades in the rule's own list (variant A of `forward`).
    lines.append("")


def execution_section(t: pd.DataFrame, lines: list[str]) -> None:
    """Live result against the rule's own list for the same trades, and missed entries."""
    for sym, fw in LIVE.items():
        a = rule_list(fw)
        a = a[a.entry_date >= LIVE_FROM.get(sym, "")]
        _execution(t[t.symbol == sym], a, OPEN_TRADES[sym], sym, lines)


def _execution(
    t: pd.DataFrame, a: pd.DataFrame, open_file: Path, sym: str, lines: list[str]
) -> None:
    if a.empty:
        return
    done = a[~a.exits.str.contains("open")]
    done = done.assign(list_pnl=done.pnl_usd.astype(float))[["entry_date", "list_pnl"]]
    lines.append(f"EXECUTION {sym} (live against the rule's own list)")
    m = t[~t.off_rule].merge(done, left_on="date", right_on="entry_date")
    if len(m):
        gap = m.pnl.sum() - m.list_pnl.sum()
        lines.append(
            f"  live {m.pnl.sum():+,.2f} vs list {m.list_pnl.sum():+,.2f}"
            f" on the same {len(m)} trade(s): gap {gap:+,.2f} USD"
        )
    open_entry = (
        json.loads(open_file.read_text(encoding="utf-8"))["entry_date"]
        if open_file.exists()
        else ""
    )
    missed = [d for d in a.entry_date if d not in set(t.date) and d != open_entry]
    lines.append(
        f"  rule entries in the list {len(a)}; not traded live: "
        + (", ".join(missed) if missed else "none")
    )
    lines.append("")


def process_section(lines: list[str]) -> None:
    now = datetime.now(NY)
    last_due = now.date() if now.time() >= time(17, 0) else now.date() - timedelta(days=1)
    due = weekdays(date.fromisoformat(rules.FORWARD_START), last_due)
    lines.append("PROCESS (weekdays; a US market holiday shows as a missing check)")
    if CHECK_LOG.exists():
        log = pd.read_csv(CHECK_LOG, dtype=str)
        have = set(log.bar_date)
        missing = [str(d) for d in due if str(d) not in have]
        lines.append(
            f"  close checks logged {len(due) - len(missing)} of {len(due)}"
            + (f"; missing {', '.join(missing)}" if missing else "")
        )
        lines.append(f"  signals logged      {int((log.result == 'SIGNAL').sum())}")
    if RUN_LOG.exists():
        runs = pd.read_csv(RUN_LOG, dtype=str)
        first = date.fromisoformat(runs.date_ny.min())
        days = [str(d) for d in weekdays(first, last_due)]
        for task, lo, hi in (
            ("open-orders", ENTRY_WINDOW[0], ENTRY_WINDOW[1]),
            ("daily-check", CHECK_FROM, time(23, 59)),
        ):
            r = runs[runs.task == task]
            ok = {
                d
                for d, hm in zip(r.date_ny, r.time_ny, strict=True)
                if lo <= time.fromisoformat(hm) <= hi
            }
            late = sorted(set(r.date_ny) - ok)
            none = [d for d in days if d not in set(r.date_ny)]
            lines.append(
                f"  {task:<12} on time {len(ok & set(days))} of {len(days)} since {first}"
                + (f"; late {', '.join(late)}" if late else "")
                + (f"; no run {', '.join(none)}" if none else "")
            )
    else:
        lines.append("  run log: no runs stamped yet (starts with the next scheduled run)")
    lines.append("")


def replay_section(lines: list[str]) -> None:
    r = replay_trades()
    if r.empty:
        return
    wins = int((r.pnl > 0).sum())
    lines += [
        "REPLAY PRACTICE (Replay Trading account; past trades, never counted above)",
        f"  trades {len(r)}  wins {wins} ({wins / len(r):.0%})  net {r.pnl.sum():+,.2f} USD"
        f"  avg {r.r.mean():+.3f} R",
        "",
    ]


def regime_section(t: pd.DataFrame, lines: list[str]) -> None:
    """Live trade results split by the regime logged at the signal close (log only)."""
    if not REGIME_LOG.exists():
        return
    log = pd.read_csv(REGIME_LOG, dtype=str)
    lines.append("REGIME LOG (readings only; no trade uses them)")
    if len(log) < REGIME_DAYS:
        lines += [
            f"  {len(log)} of {REGIME_DAYS} trading days logged; the split by regime is"
            " reported from day 60",
            "",
        ]
        return
    days = sorted(log.date)
    by_day = log.set_index("date")

    def at_signal(entry: str) -> str | None:
        earlier = [d for d in days if d < entry]
        return earlier[-1] if earlier else None

    sig = t.date.map(at_signal)
    for col in ("regime_rule", "regime_hmm"):
        label = sig.map(lambda d, c=col: by_day[c].get(d, "") if d else "")
        for name in ("risk_on", "risk_off"):
            g = t[label == name]
            lines.append(
                f"  {col:<12} {name:<9} trades {len(g)}  net {g.pnl.sum():+,.2f} USD"
                + (f"  avg {g.r.mean():+.3f} R" if len(g) else "")
            )
    lines += [f"  trades with no logged signal day: {int(sig.isna().sum())}", ""]


def report() -> None:
    t = live_trades()
    lines = [f"SPY paper routine scorecard, {datetime.now(NY):%Y-%m-%d %H:%M} New York", ""]
    ftmo_section(t, lines)
    results_section(t, lines)
    execution_section(t, lines)
    process_section(lines)
    regime_section(t, lines)
    replay_section(lines)
    text = "\n".join(lines)
    OUT.write_text(text, encoding="utf-8")
    print(text)
    print(f"file: {OUT}")


def challenge(split: str, risks: list[float]) -> None:
    """The rule's own trade list run as FTMO challenges started on every entry day.

    Each start walks forward through the list at a fixed risk per trade (a share of the
    initial balance) until the profit target is reached (pass), ``ftmo_rules.should_halt``
    fires on the FTMO limits (fail), or the data ends (unresolved). Daily bars: a trade's
    whole result is booked on its exit day, so intraday equity dips are not seen.
    """
    profile = load_profile()
    limits = ftmo_limits(profile, load_strategy())
    start_bal = profile.initial_balance
    target_pct = profile.phases[0].profit_target_pct
    df = rules.load()
    lo, hi = rules.SPLITS[split]
    t = rules.simulate(df, lo, hi)
    t = t[~t.exits.str.contains("open")].reset_index(drop=True)
    dates = list(df.date.dt.date)
    pos = {d: i for i, d in enumerate(dates)}
    entry = [pos[d] for d in t.entry_date]
    exit_day = [dates[min(i + h, len(dates) - 1)] for i, h in zip(entry, t.days_held, strict=True)]
    r = list(t.r)
    years = (t.entry_date.iloc[-1] - t.entry_date.iloc[0]).days / 365.25
    print(f"SPY dip rule as a {start_bal:,.0f} FTMO challenge, {split} trade list")
    print(
        f"{t.entry_date.iloc[0]} to {t.entry_date.iloc[-1]}: {len(t)} trades"
        f" ({len(t) / years:.0f} a year), avg {t.r.mean():+.3f} R after costs"
    )
    print(
        f"target +{target_pct:.0%}, daily limit {limits.daily_loss_limit:,.0f},"
        f" total limit {limits.overall_loss_limit:,.0f}; one start per trade"
    )
    print("risk/trade   pass   fail  unresolved  median days to pass  worst day  avg yearly")
    for risk in risks:
        unit = start_bal * risk
        outcomes: list[str] = []
        days_to_pass: list[int] = []
        worst = 0.0
        for s in range(len(t)):
            equity, res, k = start_bal, "unresolved", s
            while k < len(t):
                # trades are one at a time, so each exit day holds one trade's result
                pnl = r[k] * unit
                worst = min(worst, pnl)
                state = ftmo_rules.AccountState(
                    now_utc=datetime.combine(exit_day[k], time(21), tzinfo=UTC),
                    equity=equity + pnl,
                    day_baseline=equity,
                    overall_reference=start_bal,
                )
                equity += pnl
                if ftmo_rules.should_halt(state, limits):
                    res = "fail"
                    break
                if ftmo_rules.target_reached(equity, start_bal, target_pct):
                    res = "pass"
                    days_to_pass.append((exit_day[k] - t.entry_date.iloc[s]).days)
                    break
                k += 1
            outcomes.append(res)
        n = len(outcomes)
        med = f"{pd.Series(days_to_pass).median():.0f}" if days_to_pass else "-"
        share = {k: outcomes.count(k) / n for k in ("pass", "fail", "unresolved")}
        print(
            f"  {risk:>6.2%}  {share['pass']:>5.0%}  {share['fail']:>5.0%}"
            f"  {share['unresolved']:>9.0%}  {med:>19}"
            f"  {worst / start_bal:>8.2%}  {t.r.sum() * risk / years:>+9.1%}"
        )
    print("Not a fresh out-of-sample look: this list has been viewed many times since 2026-12-01.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd")
    st = sub.add_parser("stamp")
    st.add_argument("--task", choices=TASKS, required=True)
    ch = sub.add_parser("challenge")
    ch.add_argument("--split", choices=sorted(rules.SPLITS), default="oos")
    ch.add_argument("--risk", type=float, nargs="+", default=[0.0075, 0.01, 0.015, 0.02])
    args = ap.parse_args()
    if args.cmd == "stamp":
        stamp(args.task)
    elif args.cmd == "challenge":
        challenge(args.split, args.risk)
    else:
        report()


if __name__ == "__main__":
    main()

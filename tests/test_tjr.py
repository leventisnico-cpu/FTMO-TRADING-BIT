"""TJR sweep research model: rules and fills on hand-made bars."""

from __future__ import annotations

import sys
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "research"))
from tjr import backtest as bt
from tjr.rules import NY, Bar, Params, Signal, TjrSweep, _Frame

DAY = date(2022, 3, 2)
MIN = timedelta(minutes=1)
Row = tuple[float, float, float, float]


def at(h: int, m: int = 0, day: date = DAY) -> datetime:
    return datetime.combine(day, time(h, m), tzinfo=NY)


def overnight(symbol: str) -> list[Bar]:
    """18:00-09:29 flat at 1000 (doji candles make no swings). Asia range 980-1010, London
    range 990-1010.5, so at the open the untaken levels are 1010.5 above and 990, 980 below."""
    start = at(18, 0, DAY - timedelta(days=1))
    bars = []
    for i in range(15 * 60 + 30):
        h, lo = 1001.0, 999.0
        if i == 60:
            h, lo = 1010.0, 980.0
        if i == 10 * 60:
            h, lo = 1010.5, 990.0
        bars.append(Bar(symbol, start + MIN * i, 1000, h, lo, 1000))
    return bars


# A short: raid 1010.5, 5m break of the swing low, pull back to equilibrium, 1m break down.
SHORT: list[Row] = [
    (1000, 1003, 999, 1003),  # 09:30  5m candle 1: up
    (1003, 1005, 1002, 1005),
    (1005, 1006, 1004, 1006),
    (1006, 1007, 1005, 1007),
    (1007, 1008, 1006, 1008),
    (1008, 1008, 1005, 1005),  # 09:35  5m candle 2: down -> with candle 3 a swing low at 1003
    (1005, 1006, 1004, 1004),
    (1004, 1005, 1003, 1004),
    (1004, 1005, 1003, 1004),
    (1004, 1005, 1003, 1004),
    (1004, 1012, 1004, 1011),  # 09:40  sweeps 1010.5
    (1011, 1012, 1009, 1010),
    (1010, 1011, 1008, 1009),
    (1009, 1010, 1007, 1008),
    (1008, 1009, 1006, 1007),
    (1007, 1007, 1000, 1000),  # 09:45  5m candle closes at 996, below 1003: confirmation
    (1000, 1001, 998, 998),
    (998, 999, 996, 996),
    (996, 997, 995, 996),
    (996, 997, 995, 996),
    (996, 1000, 996, 1000),  # 09:50  pullback
    (1000, 1004, 999, 1004),  # equilibrium (1012 + 995) / 2 = 1003.5 reached
    (1004, 1005, 1001, 1002),  # down candle, up next: 1m swing low at 1000
    (1002, 1004, 1000, 1003),
    (1003, 1003, 998, 999),  # 09:54  closes below 1000: signal
    (999, 1000, 994, 995),
]


def session(symbol: str, rows: list[Row]) -> list[Bar]:
    return [Bar(symbol, at(9, 30) + MIN * i, *map(float, r)) for i, r in enumerate(rows)]


def flip(bars: list[Bar]) -> list[Bar]:
    return [
        Bar(b.symbol, b.ts, 2000 - b.open, 2000 - b.low, 2000 - b.high, 2000 - b.close)
        for b in bars
    ]


def feed(
    rows: list[Row],
    partner: list[Row] | None = None,
    params: Params | None = None,
    mirror: bool = False,
    order: int = 1,
) -> list[Signal]:
    a = overnight("NAS100") + session("NAS100", rows)
    b = overnight("US500") + session("US500", rows if partner is None else partner)
    if mirror:
        a, b = flip(a), flip(b)
    strat = TjrSweep(params)
    bars = sorted(a + b, key=lambda x: (x.ts, order * (x.symbol == "US500")))
    return [s for x in bars if (s := strat.on_bar(x)) is not None]


def test_short_sequence_end_to_end() -> None:
    (sig,) = feed(SHORT)
    assert (sig.symbol, sig.side, sig.entry) == ("NAS100", "short", 999)
    assert sig.ts == at(9, 55) and sig.enter_by == at(9, 56) and sig.exit_by == at(15, 45)
    assert sig.swept == 1010.5
    assert sig.stop == 1005  # the second high, not the 1012 sweep high
    assert sig.targets == (990, 980)  # London low, Asia low


def test_long_is_the_mirror_image() -> None:
    (sig,) = feed(SHORT, mirror=True)
    assert (sig.side, sig.entry, sig.stop, sig.targets) == ("long", 1001, 995, (1010, 1020))


def test_sweep_stop_variant_uses_the_first_extreme() -> None:
    (sig,) = feed(SHORT, params=Params(stop_at="sweep"))
    assert sig.stop == 1012 and sig.targets == (980,)  # 990 is now nearer than 1 R


def test_no_trade_when_the_partner_disagrees() -> None:
    rising = [(1000.0 + i, 1002.0 + i, 999.0 + i, 1001.0 + i) for i in range(len(SHORT))]
    assert feed(SHORT, partner=rising) == []


def test_no_trade_without_a_sweep() -> None:
    low = [(o - 5, h - 5, lo - 5, c - 5) for o, h, lo, c in SHORT]  # high 1007, under 1010.5
    assert feed(low) == []


def test_no_trade_without_a_pullback() -> None:
    falling = [(996.0 - i, 996.5 - i, 994.5 - i, 995.0 - i) for i in range(6)]
    assert feed(SHORT[:20] + falling) == []


def test_entry_cutoff_and_bias_gate() -> None:
    assert feed(SHORT, params=Params(entry_cutoff=time(9, 55))) == []
    assert len(feed(SHORT, params=Params(entry_cutoff=time(9, 56)))) == 1
    assert feed(SHORT, params=Params(use_bias=True)) == []  # flat night: no 1H / 4H structure


def test_nothing_after_the_signal_bar_can_change_it() -> None:
    assert feed(SHORT[:25]) == feed(SHORT)
    wild = [*SHORT[:25], (999.0, 1200.0, 800.0, 1100.0)]
    assert feed(wild)[0] == feed(SHORT)[0]


def test_arrival_order_inside_a_minute_does_not_change_the_setup() -> None:
    a, b = feed(SHORT)[0], feed(SHORT, order=-1)[0]
    assert (a.ts, a.side, a.entry, a.stop, a.targets) == (b.ts, b.side, b.entry, b.stop, b.targets)


def test_out_of_order_bars_are_refused() -> None:
    strat = TjrSweep()
    bar = overnight("NAS100")[0]
    strat.on_bar(bar)
    with pytest.raises(ValueError, match="not later"):
        strat.on_bar(bar)


def test_thin_night_is_not_traded() -> None:
    a = [b for b in overnight("NAS100") if not time(18, 5) < b.ts.astimezone(NY).time()]
    strat = TjrSweep()
    bars = [b for b in a if b.ts >= at(3, 0)] + session("NAS100", SHORT)
    bars += overnight("US500") + session("US500", SHORT)
    got = [strat.on_bar(b) for b in sorted(bars, key=lambda x: (x.ts, x.symbol))]
    assert all(s is None or s.symbol == "US500" for s in got)


def test_gap_and_inverse_gap() -> None:
    f = _Frame(MIN)
    for i, (o, h, lo, c) in enumerate([(10, 11, 9, 11), (11, 15, 11, 15), (15, 16, 13, 16)]):
        f.add(at(9, 30) + MIN * i, o, h, lo, c)
    (gap,) = f.gaps
    assert (gap.up, gap.low, gap.high) == (True, 11, 13)
    assert not f.breaks(11.5, False, None)  # inside the gap
    assert f.breaks(10.9, False, None)  # closed through it
    f.add(at(9, 33), 16, 16, 10, 10.9)
    assert f.gaps == []


def test_a_swing_already_broken_is_not_a_fresh_break() -> None:
    f = _Frame(MIN)
    rows = [(10, 11, 8, 9), (9, 11, 9, 10), (10, 10, 6, 7)]  # swing low 8, then a close at 7
    for i, (o, h, lo, c) in enumerate(rows):
        f.add(at(9, 30) + MIN * i, o, h, lo, c)
    assert f.breaks(7.5, False, None)
    assert not f.breaks(7.5, False, None, fresh=True)
    assert feed(SHORT, params=Params(fresh_break=True)) == feed(SHORT)


# ---------------------------------------------------------------------- fills

SIG = Signal(
    "NAS100", "long", at(10), 100.0, 90.0, (110.0, 120.0, 130.0), at(10, 1), at(15, 45), 89, "", ""
)
FREE = bt.COSTS["none"]


def series(rows: list[Row], spread: float = 0.0, start: datetime | None = None) -> bt.Series:
    t0 = pd.Timestamp(start or at(10)).tz_convert("UTC")
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"], dtype=float)
    df["ts_utc"] = [t0 + pd.Timedelta(minutes=i) for i in range(len(rows))]
    df["spread_mean"] = spread
    return bt.to_series(df)


def test_staged_exit_then_breakeven() -> None:
    t = bt.simulate(
        SIG, series([(100, 111, 99, 110), (110, 121, 109, 120), (120, 121, 99, 99)]), FREE, "staged"
    )
    assert t is not None and t["reason"] == "breakeven" and t["targets_hit"] == 2
    assert t["r"] == pytest.approx((1 + 2 + 0) / 3)


def test_stop_wins_a_bar_that_holds_both() -> None:
    s = series([(100, 111, 89, 100)])
    t, u = bt.simulate(SIG, s, FREE, "staged"), bt.simulate(SIG, s, FREE, "staged", True)
    assert t is not None and u is not None
    assert t["reason"] == "stop" and t["r"] == pytest.approx(-1) and t["ambiguous_bars"] == 1
    assert u["r"] > t["r"]  # type: ignore[operator]


def test_a_gap_through_the_stop_fills_at_the_open() -> None:
    t = bt.simulate(SIG, series([(100, 101, 99, 100), (80, 81, 79, 80)]), FREE, "staged")
    assert t is not None and t["r"] == pytest.approx(-2)


def test_costs_on_a_long_and_a_short() -> None:
    # spread 2, slippage 1: the long pays 3 on entry and 1 on the stop
    t = bt.simulate(SIG, series([(100, 101, 89, 90)], spread=2), bt.BASE, "staged")
    assert t is not None and t["r"] == pytest.approx(-(10 + 3 + 1) / 10)
    short = replace(SIG, side="short", stop=110.0, targets=(90.0,))
    s = series([(100, 108, 99, 100), (100, 100, 88, 88)], spread=2)
    t = bt.simulate(short, s, bt.BASE, "staged")
    assert t is not None and t["reason"] == "stop"  # bid 108 + spread 2 reaches 110
    assert t["r"] == pytest.approx(-(10 + 1 + 1) / 10)


def test_fixed_exit_time_exit_and_late_entry() -> None:
    t = bt.simulate(SIG, series([(100, 121, 99, 120)]), FREE, "fixed2r")
    assert t is not None and t["r"] == pytest.approx(2)
    early = replace(SIG, exit_by=at(10, 1))
    t = bt.simulate(early, series([(100, 101, 99, 100), (105, 106, 104, 105)]), FREE, "staged")
    assert t is not None and t["reason"] == "time" and t["r"] == pytest.approx(0.5)
    assert bt.simulate(SIG, series([(100, 101, 99, 100)], start=at(10, 5)), FREE, "staged") is None


def test_drawdown_and_summary() -> None:
    assert bt.max_drawdown(np.array([1.0, -2.0, 1.0, -3.0, 5.0])) == pytest.approx(4)
    t = pd.DataFrame({"r": [1.0, -1.0, 2.0], "day": [DAY, DAY, DAY + timedelta(days=7)]})
    s = bt.summary(t, draws=200)
    assert s["trades"] == 3 and s["expectancy_r"] == pytest.approx(2 / 3)
    assert s["profit_factor"] == pytest.approx(3)


def test_days_with_holes_are_dropped() -> None:
    full = series([(1, 1, 1, 1)] * 390, start=at(9, 30))
    assert bt.good_days({"a": full, "b": full}) == {DAY}
    keep = np.r_[0:100, 107:390]
    holed = bt.Series(*(getattr(full, f)[keep] for f in full.__dataclass_fields__))
    assert bt.good_days({"a": full, "b": holed}) == set()


def test_out_of_sample_stays_closed_after_a_failed_screen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = {"trades": 300, "expectancy_r": -0.01}
    text = bt.json.dumps({"variants": {"V1_primary": {"base": base}}})
    (tmp_path / "insample_summary.json").write_text(text, encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["x", "--split", "oos", "--out", str(tmp_path)])
    with pytest.raises(SystemExit, match="stays closed"):
        bt.main()


def test_loader_never_returns_later_data(tmp_path: Path) -> None:
    ts = pd.date_range("2023-12-01", "2024-02-01", freq="6h", tz=UTC)
    df = pd.DataFrame({"ts_utc": ts, "spread_mean": 1.0})
    df[["open", "high", "low", "close"]] = 1.0
    for sym in bt.SYMBOLS:
        df.to_parquet(tmp_path / f"{sym}_1m.parquet")
    got = bt.load(tmp_path, "insample")
    assert got["NAS100"].ts.max() < np.datetime64("2024-01-01")

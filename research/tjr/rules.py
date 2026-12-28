"""TJR liquidity-sweep model as fixed rules. RULES.md says where each rule comes from.

Pure: standard library only, no files, no clock, no broker, no sizing. Feed completed 1-minute
bars of BOTH indexes in time order (``on_bar``); it returns ``None`` or a ``Signal``. Everything
is decided from bars already closed; the partner index is read as of the previous minute, so the
order in which the two bars of one minute arrive does not change either index's own decision.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Literal, NamedTuple
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
MINUTE = timedelta(minutes=1)
Side = Literal["long", "short"]

ASIA, LONDON = "asia", "london"
OPEN, CLOSE = time(9, 30), time(16, 0)


class Bar(NamedTuple):
    """A completed 1-minute bar. ``ts`` is its OPEN time, timezone-aware."""

    symbol: str
    ts: datetime
    open: float
    high: float
    low: float
    close: float


@dataclass(frozen=True)
class Params:
    """Defaults are the primary variant. Every other variant is listed in RULES.md."""

    pair: tuple[str, str] = ("NAS100", "US500")
    entry_cutoff: time = time(10, 30)  # last entry time, New York
    flat_at: time = time(15, 45)
    stop_at: Literal["pullback", "sweep"] = "pullback"
    retrace: Literal["zone", "one_minute"] = "zone"
    use_bias: bool = False
    min_first_target_r: float = 1.0
    max_targets: int = 3
    min_stop_frac: float = 0.0005  # stop is never nearer than 0.05% of price
    ifvg_bars: int = 12  # an inverse gap must have formed within this many 5m bars
    h1_age: timedelta = timedelta(hours=24)
    h4_age: timedelta = timedelta(days=5)
    min_coverage: float = 0.5  # share of the Asia / London minutes that must exist
    # Added after the run (review finding, see RESULTS.md): a 1m swing already closed through
    # cannot trigger an entry later. Off by default, so the published run can be reproduced.
    fresh_break: bool = False


@dataclass(frozen=True)
class Signal:
    """Enter at market on the next bar. Equal parts leave at each target; after the first
    target the stop goes to the entry fill. ``swept`` is the level that started the setup."""

    symbol: str
    side: Side
    ts: datetime  # when the signal bar closed
    entry: float  # reference price: the signal bar's close
    stop: float
    targets: tuple[float, ...]
    enter_by: datetime
    exit_by: datetime
    swept: float
    thesis: str
    invalidation: str


@dataclass
class _Level:
    price: float
    is_high: bool
    formed: datetime
    kind: str


@dataclass
class _Gap:
    up: bool  # True: bullish gap
    low: float
    high: float
    formed: datetime
    middle_close: datetime


class _Frame:
    """Bars of one timeframe with candle-pair swings and fair value gaps.

    Swing high = an up candle followed by a down candle, at the higher wick of the two;
    swing low mirrors it. It is known only when the second candle has closed.
    """

    def __init__(self, step: timedelta) -> None:
        self.step = step
        self.bars: deque[tuple[datetime, float, float, float, float]] = deque(maxlen=3)
        self.highs: deque[tuple[datetime, float]] = deque(maxlen=2)
        self.lows: deque[tuple[datetime, float]] = deque(maxlen=2)
        self.gaps: list[_Gap] = []
        self.high_broken = self.low_broken = False  # last swing closed through since it formed

    def add(self, ts: datetime, o: float, h: float, lo: float, c: float) -> tuple[bool, bool]:
        """Append a completed bar. Returns (made a swing high, made a swing low)."""
        end = ts + self.step
        made_high = made_low = False
        self.gaps = [g for g in self.gaps if not (c < g.low if g.up else c > g.high)][-20:]
        self.high_broken |= bool(self.highs) and c > self.highs[-1][1]
        self.low_broken |= bool(self.lows) and c < self.lows[-1][1]
        if self.bars:
            _, po, ph, pl, pc = self.bars[-1]
            if pc > po and c < o:
                self.highs.append((end, max(ph, h)))
                made_high, self.high_broken = True, False
            elif pc < po and c > o:
                self.lows.append((end, min(pl, lo)))
                made_low, self.low_broken = True, False
        self.bars.append((ts, o, h, lo, c))
        if len(self.bars) == 3:
            a, b, d = self.bars
            if b[0] - a[0] == self.step and d[0] - b[0] == self.step:
                if d[3] > a[2]:
                    self.gaps.append(_Gap(True, a[2], d[3], end, d[0]))
                elif d[2] < a[3]:
                    self.gaps.append(_Gap(False, d[2], a[3], end, d[0]))
        return made_high, made_low

    def breaks(self, close: float, up: bool, since: datetime | None, fresh: bool = False) -> bool:
        """Would a bar closing here break structure, or invert every opposing gap?

        ``since`` limits both to swings and gaps formed after it; ``fresh`` ignores a swing that
        an earlier bar already closed through. Call BEFORE ``add``.
        """
        swings = self.highs if up else self.lows
        spent = fresh and (self.high_broken if up else self.low_broken)
        if swings and not spent and (since is None or swings[-1][0] > since):
            level = swings[-1][1]
            if (close > level) if up else (close < level):
                return True
        opposing = [g for g in self.gaps if g.up != up and (since is None or g.formed > since)]
        if not opposing:
            return False
        if up:
            return close > max(g.high for g in opposing)
        return close < min(g.low for g in opposing)

    def structure(self) -> int:
        """+1 higher highs and higher lows, -1 lower highs and lower lows, else 0."""
        if len(self.highs) < 2 or len(self.lows) < 2:
            return 0
        dh = self.highs[-1][1] - self.highs[0][1]
        dl = self.lows[-1][1] - self.lows[0][1]
        return 1 if dh > 0 and dl > 0 else -1 if dh < 0 and dl < 0 else 0


class _Agg:
    """Builds bars of ``minutes`` length, aligned to the New York 18:00 session start."""

    def __init__(self, minutes: int) -> None:
        self.minutes = minutes
        self.key: datetime | None = None
        self.ohlc = (0.0, 0.0, 0.0, 0.0)

    def add(self, b: Bar, mod: int) -> list[tuple[datetime, float, float, float, float]]:
        offset = (mod - 18 * 60) % (24 * 60) % self.minutes
        key = b.ts - MINUTE * offset
        done = []
        if self.key is not None and self.key != key:  # its last minute never came
            done.append((self.key, *self.ohlc))
            self.key = None
        if self.key is None:
            self.key, self.ohlc = key, (b.open, b.high, b.low, b.close)
        else:
            o, h, lo, _ = self.ohlc
            self.ohlc = (o, max(h, b.high), min(lo, b.low), b.close)
        if offset == self.minutes - 1:
            done.append((self.key, *self.ohlc))
            self.key = None
        return done


@dataclass
class _Setup:
    side: Side
    level: float
    start: datetime  # open time of the first sweep bar
    extreme: float  # furthest price beyond the level
    leg: float  # furthest price the other way since the sweep
    confirmed: datetime | None = None  # close time of the confirming 5m bar
    pullback: float = 0.0  # worst price against the trade since the confirmation
    armed: datetime | None = None  # close time of the 1m bar that reached the zone


@dataclass
class _State:
    m1: _Frame = field(default_factory=lambda: _Frame(MINUTE))
    m5: _Frame = field(default_factory=lambda: _Frame(5 * MINUTE))
    h1: _Frame = field(default_factory=lambda: _Frame(60 * MINUTE))
    h4: _Frame = field(default_factory=lambda: _Frame(240 * MINUTE))
    a5: _Agg = field(default_factory=lambda: _Agg(5))
    a60: _Agg = field(default_factory=lambda: _Agg(60))
    a240: _Agg = field(default_factory=lambda: _Agg(240))
    levels: list[_Level] = field(default_factory=list)
    flow: deque[tuple[datetime, int]] = field(default_factory=lambda: deque(maxlen=4))
    session: tuple[str, date] | None = None  # the session being measured
    s_high: float = 0.0
    s_low: float = 0.0
    s_count: int = 0
    covered: dict[str, date] = field(default_factory=dict)  # session -> last well-covered day
    setup: _Setup | None = None
    day: date | None = None
    last_ts: datetime | None = None


# name -> (start, end) as minutes of the New York day; Asia starts the evening before
_SESSIONS = {ASIA: (18 * 60, 3 * 60), LONDON: (3 * 60, 8 * 60 + 30), "ny": (570, 960)}


def _session_of(mod: int, day: date) -> tuple[str, date] | None:
    if mod >= 18 * 60:
        return ASIA, day + timedelta(days=1)
    if mod < 3 * 60:
        return ASIA, day
    if mod < 8 * 60 + 30:
        return LONDON, day
    if 570 <= mod < 960:
        return "ny", day
    return None


class TjrSweep:
    def __init__(self, params: Params | None = None) -> None:
        self.p = params or Params()
        self._st = {s: _State() for s in self.p.pair}
        self._traded: date | None = None

    # ------------------------------------------------------------------ public

    def on_bar(self, b: Bar) -> Signal | None:
        st = self._st[b.symbol]
        if st.last_ts is not None and b.ts <= st.last_ts:
            raise ValueError(f"{b.symbol}: bar {b.ts} is not later than {st.last_ts}")
        st.last_ts = b.ts
        local = b.ts.astimezone(NY)
        mod, day = local.hour * 60 + local.minute, local.date()
        in_session = 570 <= mod < 960
        open_ts = local.replace(hour=9, minute=30, second=0, microsecond=0)
        end = b.ts + MINUTE

        self._measure_sessions(st, b, mod, day)
        fives = self._roll(st, b, mod)

        signal: Signal | None = None
        if in_session:
            if st.day != day:
                st.day, st.setup = day, None
            self._advance(st, b, end, fives)
            if (
                st.setup is not None
                and st.setup.armed is not None
                and self._traded != day
                and mod + 1 < self.p.entry_cutoff.hour * 60 + self.p.entry_cutoff.minute
                and st.covered.get(ASIA) == day
                and st.covered.get(LONDON) == day
            ):
                signal = self._trigger(st, st.setup, b, end, open_ts, local)
            self._sweep(st, b, open_ts)
        st.m1.add(b.ts, b.open, b.high, b.low, b.close)
        st.levels = [
            v for v in st.levels if not (b.high > v.price if v.is_high else b.low < v.price)
        ]
        if signal is not None:
            self._traded, st.setup = day, None
        return signal

    # ------------------------------------------------------------------ levels

    def _measure_sessions(self, st: _State, b: Bar, mod: int, day: date) -> None:
        now = _session_of(mod, day)
        if st.session is not None and now != st.session:
            name, s_day = st.session
            start, stop = _SESSIONS[name]
            if st.s_count >= self.p.min_coverage * ((stop - start) % (24 * 60)):
                st.covered[name] = s_day
                # Only the newest session of each name counts. A bar since the session ended
                # cannot have crossed it: this is the first bar after it.
                st.levels = [v for v in st.levels if v.kind != name]
                st.levels.append(_Level(st.s_high, True, b.ts, name))
                st.levels.append(_Level(st.s_low, False, b.ts, name))
            st.session = None
        if now is None:
            return
        if st.session is None:
            st.session, st.s_high, st.s_low, st.s_count = now, b.high, b.low, 1
        else:
            st.s_high, st.s_low = max(st.s_high, b.high), min(st.s_low, b.low)
            st.s_count += 1

    def _roll(self, st: _State, b: Bar, mod: int) -> list[tuple[datetime, int]]:
        """Update the higher frames. Returns (close time, direction) of 5m breaks."""
        out = []
        for bar in st.a5.add(b, mod):
            ts, close = bar[0], bar[4]
            old = ts - self.p.ifvg_bars * st.m5.step
            st.m5.gaps = [g for g in st.m5.gaps if g.formed >= old]
            up, down = st.m5.breaks(close, True, None), st.m5.breaks(close, False, None)
            st.m5.add(*bar)
            if up != down:
                event = (ts + st.m5.step, 1 if up else -1)
                st.flow.append(event)
                out.append(event)
        for agg, frame, kind, age in (
            (st.a60, st.h1, "h1", self.p.h1_age),
            (st.a240, st.h4, "h4", self.p.h4_age),
        ):
            for bar in agg.add(b, mod):
                hi, lo = frame.add(*bar)
                formed = bar[0] + frame.step
                st.levels = [v for v in st.levels if v.kind != kind or formed - v.formed <= age]
                if hi:
                    st.levels.append(_Level(frame.highs[-1][1], True, formed, kind))
                if lo:
                    st.levels.append(_Level(frame.lows[-1][1], False, formed, kind))
        return out

    # ------------------------------------------------------------------ setup

    def _sweep(self, st: _State, b: Bar, open_ts: datetime) -> None:
        live = [v for v in st.levels if v.formed <= open_ts]
        highs = [v.price for v in live if v.is_high and b.high > v.price]
        lows = [v.price for v in live if not v.is_high and b.low < v.price]
        if bool(highs) == bool(lows):
            return  # nothing swept, or both sides in one bar
        side: Side = "short" if highs else "long"
        if st.setup is not None and st.setup.side == side:
            return  # _advance already tracks the new extreme
        if highs:
            st.setup = _Setup("short", max(highs), b.ts, b.high, b.low)
        else:
            st.setup = _Setup("long", min(lows), b.ts, b.low, b.high)

    def _advance(
        self, st: _State, b: Bar, end: datetime, fives: list[tuple[datetime, int]]
    ) -> None:
        su = st.setup
        if su is None:
            return
        long = su.side == "long"
        s = 1 if long else -1  # prices times s read as a long
        adverse, favourable = (b.low, b.high) if long else (b.high, b.low)
        if s * adverse < s * su.extreme:  # a new extreme: the turn has to be confirmed again
            su.extreme, su.leg = adverse, favourable
            su.confirmed = su.armed = None
        if su.confirmed is not None:
            su.pullback = min(su.pullback, adverse) if long else max(su.pullback, adverse)
            if su.armed is None and self._retraced(st, su, adverse, s):
                su.armed = end
        if s * favourable > s * su.leg:
            su.leg = favourable
        for ts, direction in fives:
            if su.confirmed is None and ts > su.start and direction == s:
                su.confirmed, su.pullback = ts, adverse

    def _retraced(self, st: _State, su: _Setup, adverse: float, s: int) -> bool:
        assert su.confirmed is not None
        if self.p.retrace == "one_minute":  # a completed 1m swing against the trade is enough
            swings = st.m1.highs if s < 0 else st.m1.lows
            return bool(swings) and swings[-1][0] > su.confirmed
        if s * adverse <= s * (su.extreme + su.leg) / 2:
            return True
        near = [
            g.high if s > 0 else g.low
            for g in st.m5.gaps
            if g.up == (s > 0) and g.middle_close > su.start
        ]
        return any(s * adverse <= s * edge for edge in near)

    def _trigger(
        self,
        st: _State,
        su: _Setup,
        b: Bar,
        end: datetime,
        open_ts: datetime,
        local: datetime,
    ) -> Signal | None:
        assert su.armed is not None and su.confirmed is not None
        if su.armed >= end:
            return None  # the bar that reached the zone cannot also be the trigger
        long = su.side == "long"
        s = 1 if long else -1
        if not st.m1.breaks(b.close, long, su.confirmed, self.p.fresh_break):
            return None
        if self._partner_flow(b.symbol, b.ts) != s:
            return None
        if self.p.use_bias and not (st.h1.structure() == s and st.h4.structure() == s):
            return None
        stop = su.pullback if self.p.stop_at == "pullback" else su.extreme
        risk = max(s * (b.close - stop), self.p.min_stop_frac * b.close)
        stop = b.close - s * risk
        nearest = b.close + s * self.p.min_first_target_r * risk
        targets = sorted(
            {
                v.price
                for v in st.levels
                if v.is_high == long
                and v.formed <= open_ts
                and s * v.price >= s * nearest
                and not (b.high > v.price if long else b.low < v.price)
            },
            reverse=not long,
        )[: self.p.max_targets]
        if not targets:
            return None
        word = "low" if long else "high"
        return Signal(
            symbol=b.symbol,
            side=su.side,
            ts=end,
            entry=b.close,
            stop=stop,
            targets=tuple(targets),
            enter_by=end + MINUTE,
            exit_by=local.replace(
                hour=self.p.flat_at.hour, minute=self.p.flat_at.minute, second=0, microsecond=0
            ),
            swept=su.level,
            thesis=f"swept the {word} at {su.level}, then a 5m turn both indexes agree on",
            invalidation=f"trades through {stop:.2f}",
        )

    def _partner_flow(self, symbol: str, asof: datetime) -> int:
        a, c = self.p.pair
        flow = self._st[c if symbol == a else a].flow
        return next((d for ts, d in reversed(flow) if ts <= asof), 0)

# TJR liquidity-sweep model: rules fixed before the run

Written 2026-12-28, committed before any result was seen. Nothing here changes after the run;
a changed rule is a new test. Code: `rules.py` (decisions), `backtest.py` (fills and costs).
Research only. It places no orders and is not wired into the bot.

## Question

Does the sequence *sweep, 5-minute turn, 5-minute retrace, 1-minute turn*, with a stop at the
pullback and staged exits, make money after costs on NAS100 and US500?

## What was already tested

The sweep model has failed every time it was tested in Nico's repositories.

| test | trades | mean R after costs |
|---|---|---|
| Family 5: 15m bars | 84 | -0.037 |
| Family 6: 1m bars, US500 | 124 | -0.082 |
| Family 7: with SMT divergence | 65 | -0.331 |
| Family 11: enter on the break, with trend | 274 | -0.086 |
| Family 13: this four-step sequence, 2R target | 697 | -0.056 |
| Family 13 entries, 5-step exit, flat by the close / held | 697 | -0.038 / -0.004 |
| Trading-bot-2.0 `research/tjr_ny_sweep_bos.md`: SPY / QQQ, two-sided | 11 / 13 | -0.23 / -0.08 |
| same, SMH, two-sided | 9 | +1.45 (too few to mean anything) |

Families 5 to 13 used 2020-2023 HistData ticks. Their code and reports were still uncommitted on
Nico's PC on 2026-12-28, apart from the family 13 trade list
(`research/sweep_mtf_5step_trades.csv`). The ledger there shows 13 in-sample runs and no
out-of-sample run. 2020-2023 has therefore been used many times, so a pass on it is only a screen.

Family 13 is close to this test. What it did not have, and TJR's 2026 video does: both indexes must
agree on the 5-minute, the day ends at 10:30, the stop sits at the second high or low, and
exits are staged at the next draws on liquidity. This test adds those.

## Rules

Sources: **[V26]** *My UPDATED Day Trading Strategy (2026)*, **[PTP]** *Path to Profitability:
TJR's Strategy Explained*, **[TIME]** *Time Theory*, **[BOS]** *Break of Structure* (links below).
**[GUESS]** marks what he leaves open and I had to fix.

1. **Clock.** New York time. Asia 18:00-03:00, London 03:00-08:30 [TIME]. Sweeps count from 09:30
   [V26]. Last entry before 10:30: "By 10:30, I'm done" [V26][TIME]. He says that about days
   with no aligned setup, and also that trading until the close is technically possible, so using
   it as a hard cut-off is a [GUESS]; V4 tests the other reading.
2. **Draws on liquidity.** Asia, London, 1-hour and 4-hour highs and lows [V26]; previous day's high
   and low [PTP], taken from 09:30-16:00 [GUESS]. Only levels formed by 09:30 and not traded through
   since [GUESS]. 1H swings live 24 hours, 4H swings 5 days [GUESS]. If Asia or London has under half
   its minutes, no trade [GUESS].
3. **Swing.** Up candle then down candle, at the higher wick; mirrored for a low. This is the
   definition in the project's TJR skill, which attributes it to him. I did not find it in the
   break-of-structure video, so treat it as a [GUESS].
4. **Sweep.** A 1-minute bar trades through a draw. High swept: look short. Low swept: look long
   [V26]. A sweep of the other side replaces the setup. A new extreme on the same side means the
   turn must be confirmed again [GUESS].
5. **5-minute turn.** A 5-minute candle *closes* beyond the last 5-minute swing, not a wick [BOS],
   or closes through every opposing fair value gap of the last hour [V26][PTP]; the one-hour limit is
   a [GUESS].
6. **Both indexes agree** [V26]. The other index's latest 5-minute turn points the same way
   [GUESS on how to measure it].
7. **5-minute retrace.** Price returns to equilibrium (half of the move from the sweep extreme) or
   into a 5-minute fair value gap of the move [V26][PTP].
8. **1-minute turn.** On a later bar, a 1-minute close beyond the last 1-minute swing, or through
   every opposing 1-minute gap, made since step 5 [V26][PTP]. Enter at the next bar's open.
9. **Stop** at the pullback's extreme: "above the second high" [V26]. Never nearer than 0.05% of
   price [GUESS].
10. **Exits.** Equal parts at the next three untouched draws; stop to break-even after the first
    [V26]. "Three" and "equal" are a [GUESS] based on "take profit one, two and three" [PTP]. Draws
    nearer than 1R are skipped, and without a draw there is no trade [GUESS]. Flat at 15:45 [GUESS].
11. **One trade a day** over both indexes. "The less trades, the better" [V26]; the number is a [GUESS].

He says he leaves the exact steps out on purpose and trades with discretion [PTP]. This tests a
mechanical reading of the method, not him.

## Variants: six, all listed here before the run

**V1 alone decides the verdict.** The others show whether the answer hangs on one guess. A good
result from V2-V6 cannot rescue V1; it would only be an idea for a new test.

| | change from V1 | why |
|---|---|---|
| V1_primary | none | the rules above |
| V2_bias_rr15 | 1H and 4H structure must both agree; first target at least 1.5R | gates in the project's TJR skill |
| V3_sweep_stop | stop beyond the sweep extreme | [PTP] "above these highs" |
| V4_all_session | entries until 15:00 | he says it is possible until the close |
| V5_fixed_2r | same entries, 2R target, break-even at 1R | the exit family 13 used |
| V6_1m_retrace | step 7 replaced by any 1-minute swing against the trade | his simpler version in [V26] |

## Data and costs

- HistData ticks made into 1-minute bid bars with the mean spread of each minute (from Nico's PC).
  They are index prices for CFDs, not ES/NQ futures. The files are not in the repository.
- In-sample 2020-01-01 to 2023-12-31. **Out-of-sample 2024-2025, untouched.** 2026 is the holdout and
  the script has no option for it.
- A day is dropped if either index has a hole over 5 minutes between 09:30 and 16:00. That also
  drops early closes.
- Spread: the larger of the recorded one and 1.0 (NAS100) or 0.5 (US500) points. Slippage 1.0 / 0.25
  points on entries, stops and timed exits. No commission. These are the bot's own figures, still
  marked as unverified on the FTMO demo. Stress: spread x1.5, slippage x2.
- No news filter: he teaches none as a hard rule in the sources above [GUESS].
- One-minute bars cannot show what came first inside a bar, so the stop always wins. The report also
  prints the opposite assumption, to show how much it matters.

## Pass or fail, fixed now

1. **Screen.** V1 in-sample: at least 100 trades and mean R above 0 after base costs. If it fails,
   out-of-sample stays closed (the script refuses to open it) and the verdict is **NOT PROVEN**.
2. **Proof.** V1 out-of-sample, run once: at least 100 trades, the 95% interval of mean R (weeks
   resampled) above 0, and mean R above 0 under stress costs. Anything less is **NOT PROVEN**.
3. "Proven" here would still not open a paid challenge or real money. `SPEC.md` asks for +0.25R,
   500 trades and 60 days of forward testing.

## Sources

His videos, read through third-party transcripts and an AI summary, so wording may be slightly off.

- [V26] [video](https://www.youtube.com/watch?v=8PYgFVB0GHE), [transcript](https://sozai.app/transcript/updated-day-trading-strategy-2026/), [summary](https://youtubesummary.com/summary/8PYgFVB0GHE)
- [PTP] [transcript](https://sozai.app/transcript/path-to-profitability-tjr-strategy/)
- [TIME] [transcript](https://sozai.app/transcript/path-to-profitability-time-theory/)
- [BOS] [transcript](https://sozai.app/transcript/path-to-profitability-break-structure/)

Other people's tests of their own versions, read before this run and not checked:
[RawEdge](https://www.rawedge.io/blog/tjr-strategy-backtest) (2020-2026, 79.5% deepest drawdown at his
costs, 2026 positive with three days making most of it; it sells a strategy builder) and
[PickMyTrade](https://blog.pickmytrade.trade/tjr-trading-strategy-asia-sweep-backtest/) (Asia sweeps on
Nasdaq 2023-2026, best of 384 settings, profit factor 1.35 in 2025-2026). Both looked at years this test
holds back, so those years are not completely unknown to me.

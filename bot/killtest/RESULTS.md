# EURUSD Edge Kill-Test — Results

**Date:** 2026-06-16 · **Branch:** `killtest/eurusd-edge-screen`
**Data:** real EURUSD via yfinance (freshly downloaded). The market-property probes use **no
repo synthetic data and no strategy code**, so they are immune to the regime look-ahead leak.

## Data (real, downloaded fresh)
| Timeframe | Bars | Span |
|---|---|---|
| Daily (1d) | 5,848 | 2003-12 → 2026-06 (~22 y) |
| Hourly (1h) | 17,263 | ~2 y |
| 15-min (15m) | 5,629 | ~60 d |

## Market-property probes — does the bot's traded horizon have exploitable structure?
| Timeframe | ER20 (vs RW) | AR(1) half-life | max\|ACF 1–20\| | VR5 (vs RW) | Read |
|---|---|---|---|---|---|
| **15m** (bot trades here) | 0.200 (rw 0.214) | 553 bars (~5.8 d) | 0.030 | 0.945 (rw 1.026) | **random walk** |
| **1h** | 0.215 (rw 0.196) | 3,371 bars | 0.022 | 0.958 (rw 1.014) | **random walk** |
| 1d | 0.189 (rw 0.215) | 270 bars (~1 y) | 0.176 | 0.688 (rw 1.051) | weak daily reversal |

**Findings**
- **Trend:** Efficiency Ratio at/below its random-walk control on every timeframe → **no
  followable trend.** Undercuts EMA crossover and break-of-structure trend-following.
- **Mean-reversion:** AR(1) β ≈ 0 everywhere; half-life is hundreds-to-thousands of bars at the
  traded horizons → **no tradeable reversion** at M15/H1. Undercuts BB+RSI mean-reversion.
- **Predictability:** at **M15 and H1** — the timeframes the bot actually trades — max|ACF| ≈
  0.02–0.03 and variance ratios ≈ 0.94–0.98 → **statistically indistinguishable from a random
  walk.** There is no structure for any of the four strategies to capture there.
- **The one real exception:** **daily** short-term reversal — lag-1 ACF −0.18, VR5 0.69 vs 1.05
  for a random walk. Genuine and economically familiar — but (a) it is the *daily* timeframe,
  not the bot's M15; (b) it is a crowded, heavily-researched effect; (c) it is untested against
  costs. It is a *separate hypothesis* (the books' "widen to daily swing"), not a rescue of the
  current bot.

## Verdict
- **The M15/H1 thesis — where the entire bot operates — is killed on real, leak-immune data.**
  At those horizons EURUSD is a random walk: no trend, no usable reversion, no linear
  predictability. The strategies are trying to extract structure the data does not contain there.
- Combined with the already-confirmed evidence-integrity failures (future-peeking regime gate,
  synthetic backtests passing as real, a length-blind DSR deflating against 41 of 491 trials),
  the rational call is to **shelve the M15 bot thesis.**
- The only forward-looking lead is **daily** mean-reversion — a different timeframe, a different
  (crowded) strategy, unproven after costs. If the trading goal persists, that is the hypothesis
  to test next, as its own small project, not by reviving the M15 machinery.

## Cost-sign-flip (strategy-level, real data)
Faithful reimplementations of the two families, zero vs realistic retail cost (~1.9 bp round trip):

| TF | Strategy | trades | Sharpe (zero) | Sharpe (cost) | total ret (cost) | honest read |
|---|---|---|---|---|---|---|
| **15m** | EMA crossover | 242 | +0.52 | **−2.85** | −3.8% | **DEAD** |
| **15m** | BB+RSI MR | 166 | −0.67 | **−2.71** | −2.0% | **DEAD** |
| 1h | EMA crossover | 759 | −0.30 | −1.01 | −18.8% | DEAD |
| 1h | BB+RSI MR | 574 | +0.76 | +0.27 | +2.7% | noise (see below) |
| 1d | EMA crossover | 250 | +0.05 | +0.03 | −5.9% | loses money |
| 1d | BB+RSI MR | 140 | +0.19 | +0.18 | +24% / 22y (~1%/yr) | noise (see below) |

**Honest interpretation — the script's "SURVIVES" flag (Sharpe>0) is naive; none of these is an edge:**
- **At M15 — the bot's actual timeframe — both strategies are destroyed by cost** (Sharpe
  collapses to −2.7 / −2.85). This is the decisive result.
- The positive cells are at H1/D1 (not the bot's timeframe), **in-sample, single-run, undeflated.**
  We tested 6 cells; the best is Sharpe 0.27 — what the max of 6 noise draws looks like. Under the
  project's *own* deflated-Sharpe standard (DSR ≥ 0.95) and the honest 491-trial count, a raw
  0.18–0.27 deflates to clearly negative.
- 1d EMA "survives" only by the naive flag: its Sharpe is ~0 and its total return is **negative**.
  1d MR earns ~1%/yr — economically trivial and within noise.

Net: **no strategy clears a real bar on real data; at the bot's M15 timeframe they lose decisively
after cost.** This confirms the shelve verdict from an independent, strategy-level angle.

## Caveats (honest)
- Fast screen, not a full walk-forward. The 15m series is only ~60 days (yfinance cap); the daily
  series is 22 years and the hourly ~2 years, so the M15-is-a-random-walk read is corroborated by
  the much longer H1 sample but the 15m sample alone is short.
- yfinance daily FX close can carry minor timing/rollover quirks; the daily-reversal magnitude
  should be re-checked on a tick-sourced feed before being trusted as tradeable.
- Next step if pursued: the strategy-level **cost-sign-flip** test (do EMA/MR survive realistic
  retail cost on this real data?) — see `cost_flip.py`.

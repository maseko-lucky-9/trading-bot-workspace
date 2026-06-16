# ⚠️ SHELVED — 2026-06-16

**This MT5 trading bot is shelved. It has no demonstrated edge. Do not deploy real capital.**

A real-data, leak-immune kill-test (`bot/killtest/RESULTS.md`, branch `killtest/eurusd-edge-screen`)
showed that at **M15/H1 — the timeframes this bot trades — EURUSD is statistically a random walk**,
and both strategy families (EMA crossover, Bollinger+RSI mean-reversion) **lose money after
realistic cost** (net Sharpe −2.85 / −2.71 at M15). The apparent backtest performance was an
artifact of confirmed bugs: a future-peeking regime gate, synthetic data passing as real, a
non-out-of-sample CV, and a length-blind Deflated Sharpe deflating 41 of an honest 491 trials.

The **engineering is sound** (HTTP bridge, backtest engine, risk module, validation scripts); the
**trading thesis is not**. The launchd agents (`com.ltmas.mt5bot.{bot,bridge,healthcheck}`) have
been unloaded; re-enable with `launchctl load ~/Library/LaunchAgents/com.ltmas.mt5bot.*.plist`.

**Before reopening:** do not revive this without a *new, falsifiable* hypothesis tested on real
data. The only data-supported lead is a weak, crowded **daily** mean-reversion (~1%/yr) — a
separate small project, not a rescue of the M15 system.

Full verdict & path: `~/.claude/plans/i-need-a-full-cached-lecun.md`.

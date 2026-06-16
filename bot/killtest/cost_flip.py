"""
Kill-test, Step 3: cost-sign-flip on the two strategy TYPES, on real EURUSD data.

Faithful self-contained reimplementations of the repo's two families (EMA-crossover trend,
Bollinger+RSI mean-reversion) — avoids the leaky regime gate and fragile engine imports, and
the market-property probes already showed structure is implementation-independent. Runs each at
ZERO cost and REALISTIC retail cost; reports net Sharpe and whether the sign survives cost.
Chan's test: an "edge" whose sign flips under realistic cost is not an edge.
"""
from __future__ import annotations
import json
import numpy as np
import pandas as pd

# realistic retail EURUSD all-in, expressed as price-fraction per SIDE of a position change
# ~1 pip spread/2 + ~0.5 pip slippage + ~commission  ->  ~1.0 pip (0.0001) per side at px~1.08
COST_PER_SIDE = 0.0001 / 1.08  # ≈ 0.93 bp per side; round trip ≈ 1.9 bp

def ema(x, n):
    return pd.Series(x).ewm(span=n, adjust=False).mean().to_numpy()

def rsi(close, n=14):
    d = np.diff(close, prepend=close[0])
    up = np.where(d > 0, d, 0.0); dn = np.where(d < 0, -d, 0.0)
    ru = pd.Series(up).ewm(alpha=1/n, adjust=False).mean().to_numpy()
    rd = pd.Series(dn).ewm(alpha=1/n, adjust=False).mean().to_numpy()
    rs = np.where(rd > 0, ru / rd, np.inf)
    return 100 - 100 / (1 + rs)

def positions_ema(close, fast=9, slow=21):
    f, s = ema(close, fast), ema(close, slow)
    return np.sign(f - s)  # +1 long when fast>slow, -1 short

def positions_mr(close, n=20, k=2.0, rsi_n=14):
    s = pd.Series(close)
    ma = s.rolling(n).mean().to_numpy()
    sd = s.rolling(n).std(ddof=0).to_numpy()
    upper, lower = ma + k * sd, ma - k * sd
    r = rsi(close, rsi_n)
    pos = np.zeros(len(close))
    cur = 0.0
    for i in range(len(close)):
        if np.isnan(ma[i]):
            pos[i] = 0.0; continue
        if cur == 0.0:
            if close[i] < lower[i] and r[i] < 30: cur = 1.0
            elif close[i] > upper[i] and r[i] > 70: cur = -1.0
        else:  # exit on reversion to mid band
            if (cur > 0 and close[i] >= ma[i]) or (cur < 0 and close[i] <= ma[i]): cur = 0.0
        pos[i] = cur
    return pos

def evaluate(close, pos, bars_per_year, cost_per_side):
    r = np.diff(close) / close[:-1]                 # bar returns
    pos = pos[:-1]                                   # position held into the return
    held = np.concatenate([[0.0], pos])              # for turnover calc
    turn = np.abs(np.diff(np.concatenate([[0.0], pos])))
    def stats(cost):
        net = pos * r - turn * cost
        mu, sd = net.mean(), net.std()
        sharpe = (mu / sd * np.sqrt(bars_per_year)) if sd > 0 else 0.0
        return dict(sharpe=round(float(sharpe), 3),
                    total_ret=round(float(np.prod(1 + net) - 1), 4),
                    trades=int((turn > 0).sum()),
                    mean_bp=round(float(mu * 1e4), 4))
    return {"zero_cost": stats(0.0), "real_cost": stats(cost_per_side)}

BARS_PER_YEAR = {"15m": 96 * 252, "1h": 24 * 252, "1d": 252}

def main():
    out = []
    for tf in ("15m", "1h", "1d"):
        try:
            df = pd.read_parquet(f"killtest/data/EURUSD_{tf}.parquet")
        except FileNotFoundError:
            continue
        close = df["close"].to_numpy(float)
        bpy = BARS_PER_YEAR[tf]
        for name, pos in (("EMA_crossover", positions_ema(close)),
                          ("BB_RSI_mean_rev", positions_mr(close))):
            ev = evaluate(close, pos, bpy, COST_PER_SIDE)
            z, rc = ev["zero_cost"], ev["real_cost"]
            flip = (np.sign(z["sharpe"]) != np.sign(rc["sharpe"])) or rc["sharpe"] <= 0
            row = {"tf": tf, "strategy": name, "bars": len(close),
                   "sharpe_zero": z["sharpe"], "sharpe_cost": rc["sharpe"],
                   "trades": z["trades"], "ret_zero": z["total_ret"], "ret_cost": rc["total_ret"],
                   "edge_survives_cost": bool(rc["sharpe"] > 0 and not flip)}
            out.append(row)
            print(f"[{tf:3s}] {name:16s} bars={len(close):6d} trades={z['trades']:5d}  "
                  f"Sharpe zero={z['sharpe']:+.2f}  cost={rc['sharpe']:+.2f}  "
                  f"ret zero={z['total_ret']:+.3f} cost={rc['total_ret']:+.3f}  "
                  f"-> {'SURVIVES' if row['edge_survives_cost'] else 'DEAD'}")
    with open("killtest/cost_flip_result.json", "w") as f:
        json.dump(out, f, indent=2)
    print("\nsaved killtest/cost_flip_result.json")
    any_survive = any(r["edge_survives_cost"] for r in out)
    print("\nBOTTOM LINE:", "at least one strategy survives cost (investigate)" if any_survive
          else "NO strategy/timeframe survives realistic cost — confirms the kill signal.")

if __name__ == "__main__":
    main()

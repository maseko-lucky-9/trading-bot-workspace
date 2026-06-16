"""
Kill-test, Step 1+2: fetch REAL EURUSD data and run leak-immune market-property probes.

Pure numpy/pandas/yfinance. No statsmodels, no repo imports, no strategy code — so the
results are immune to the regime look-ahead leak. Answers one question per timeframe:
does real EURUSD have any exploitable TREND or MEAN-REVERSION structure, vs a random walk?

Outputs: killtest/data/EURUSD_<tf>.parquet for whatever downloads, and a printed report.
"""
from __future__ import annotations
import sys, time, json
import numpy as np
import pandas as pd

DATA = "killtest/data"

def fetch(interval: str, period: str, tries: int = 4) -> pd.DataFrame | None:
    import yfinance as yf
    for k in range(tries):
        try:
            df = yf.download("EURUSD=X", interval=interval, period=period,
                             auto_adjust=True, progress=False, threads=False)
            if df is not None and len(df) > 50:
                if isinstance(df.columns, pd.MultiIndex):
                    df.columns = [c[0] for c in df.columns]
                df = df.rename(columns=str.lower)[["open", "high", "low", "close"]].dropna()
                return df
        except Exception as e:
            print(f"  fetch {interval}/{period} try {k+1} failed: {e}", file=sys.stderr)
        time.sleep(3 * (k + 1))
    return None

# ---- probes -----------------------------------------------------------------
def efficiency_ratio(close: np.ndarray, n: int) -> np.ndarray:
    c = close
    net = np.abs(c[n:] - c[:-n])
    absd = np.abs(np.diff(c))
    denom = np.convolve(absd, np.ones(n), "valid")  # rolling sum of n abs-moves
    denom = denom[: len(net)]
    with np.errstate(divide="ignore", invalid="ignore"):
        er = np.where(denom > 0, net / denom, np.nan)
    return er[~np.isnan(er)]

def ar1_halflife(price: np.ndarray) -> tuple[float, float]:
    """Regress dp_t on p_{t-1}: dp = a + b*p_{t-1}. half-life = -ln2/ln(1+b)."""
    x = price[:-1]
    dp = np.diff(price)
    X = np.column_stack([np.ones_like(x), x])
    beta, *_ = np.linalg.lstsq(X, dp, rcond=None)
    b = beta[1]
    if b >= 0 or (1 + b) <= 0:
        return b, float("inf")
    return b, -np.log(2) / np.log(1 + b)

def acf(r: np.ndarray, lags: int = 20) -> list[float]:
    r = r - r.mean()
    out = []
    for k in range(1, lags + 1):
        a, b = r[:-k], r[k:]
        d = np.sqrt((a @ a) * (b @ b))
        out.append(float((a @ b) / d) if d > 0 else 0.0)
    return out

def variance_ratio(r: np.ndarray, q: int) -> float:
    n = len(r)
    mu = r.mean()
    var1 = np.sum((r - mu) ** 2) / (n - 1)
    rq = np.convolve(r, np.ones(q), "valid")  # overlapping q-period returns
    varq = np.sum((rq - q * mu) ** 2) / (n - q)
    return float(varq / (q * var1)) if var1 > 0 else float("nan")

def random_walk_like(close: np.ndarray, seed: int = 7) -> np.ndarray:
    r = np.diff(np.log(close))
    rng = np.random.default_rng(seed)
    sim = rng.normal(r.mean(), r.std(), len(r))
    return np.exp(np.concatenate([[np.log(close[0])], np.cumsum(sim) + np.log(close[0])]))[1:]

def probe(name: str, close: np.ndarray) -> dict:
    close = np.asarray(close, float)
    r = np.diff(np.log(close))
    ctrl = random_walk_like(close)
    res = {"timeframe": name, "bars": len(close)}
    for n in (10, 20, 50):
        er = efficiency_ratio(close, n)
        erc = efficiency_ratio(ctrl, n)
        res[f"ER{n}_median"] = round(float(np.median(er)), 4)
        res[f"ER{n}_rwctrl"] = round(float(np.median(erc)), 4)
    b, hl = ar1_halflife(close)
    res["ar1_beta"] = round(float(b), 8)
    res["halflife_bars"] = (round(float(hl), 1) if np.isfinite(hl) else "inf(no mean-reversion)")
    res["acf_lags1_5"] = [round(x, 4) for x in acf(r, 20)[:5]]
    res["acf_max_abs_1_20"] = round(float(np.max(np.abs(acf(r, 20)))), 4)
    for q in (2, 5, 10):
        res[f"VR{q}"] = round(variance_ratio(r, q), 4)
        res[f"VR{q}_rwctrl"] = round(variance_ratio(np.diff(np.log(ctrl)), q), 4)
    return res

def interpret(p: dict) -> list[str]:
    out = []
    er = p["ER20_median"]; erc = p["ER20_rwctrl"]
    out.append(f"  trend: ER20 median {er} vs random-walk {erc} -> "
               + ("ABOVE noise (some trend)" if er > erc * 1.15 else "indistinguishable from random walk (no followable trend)"))
    hl = p["halflife_bars"]
    out.append(f"  mean-reversion: half-life {hl} (AR1 beta {p['ar1_beta']}) -> "
               + ("reversion exists" if isinstance(hl, (int, float)) and hl < 200 else "no usable mean-reversion at this timeframe"))
    out.append(f"  predictability: max|ACF(1..20)| {p['acf_max_abs_1_20']}, VR5 {p['VR5']} (rw {p['VR5_rwctrl']}) -> "
               + ("some linear structure" if p["acf_max_abs_1_20"] > 0.08 or abs(p["VR5"] - 1) > 0.15 else "no linear predictability beyond noise"))
    return out

def main():
    targets = [("1d", "max"), ("1h", "730d"), ("15m", "60d")]
    got = {}
    for interval, period in targets:
        print(f"fetching EURUSD {interval} ({period}) ...", file=sys.stderr)
        df = fetch(interval, period)
        if df is None:
            print(f"  -> FAILED {interval}", file=sys.stderr); continue
        path = f"{DATA}/EURUSD_{interval}.parquet"
        df.to_parquet(path)
        got[interval] = df
        print(f"  -> {len(df)} bars  {df.index[0]} .. {df.index[-1]}  saved {path}", file=sys.stderr)

    print("\n" + "=" * 78)
    print("EURUSD MARKET-PROPERTY PROBES (real data, leak-immune)")
    print("=" * 78)
    report = []
    for interval, df in got.items():
        p = probe(interval, df["close"].to_numpy())
        report.append(p)
        print(f"\n[{interval}]  {p['bars']} bars")
        print("  " + json.dumps({k: v for k, v in p.items() if k not in ('timeframe',)}, default=str))
        for line in interpret(p):
            print(line)
    with open("killtest/market_probes_result.json", "w") as f:
        json.dump(report, f, indent=2, default=str)
    print("\nsaved killtest/market_probes_result.json")
    if not got:
        print("\nNO DATA FETCHED — network/yfinance blocked. Cannot run kill-test on real data.")
        sys.exit(2)

if __name__ == "__main__":
    main()

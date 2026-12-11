"""Deflated Sharpe, cost sensitivity and a simple ADV capacity screen."""
import json
import math
import os
import statistics as st
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import study_final as sf  # noqa: E402

TRADES = 972          # Stage A 540 + Stage B 432, under-counts fusion/pro/refine
N_LIST = (10, 20, 50, 60, 70, 80, 90, 100, 972, 1200, 5000)
GAMMA = 0.5772156649015329


def norm_ppf(p):
    return st.NormalDist().inv_cdf(p)


def norm_cdf(x):
    return st.NormalDist().cdf(x)


def met(m):
    return {k: round(m[k], 4) for k in
            ("cagr", "max_dd", "calmar", "sharpe", "sortino", "exposure",
             "trades", "win_rate", "avg_hold", "final")}


def main():
    prices = sf.fetch_hfq()
    codes = list(sf.IND_CODES)
    sf.CODES = codes
    sf.sb.CODES = codes
    feats = sf.sb.compute_features(prices, {c: [] for c in codes})
    for c in codes:
        sf.add_pro_features(feats[c]["f"], feats[c]["h"], feats[c]["l"])
    sf.register_conditions()
    sf.sb.ALL_BUYS["rsi_adx20"] = (lambda f: [
        a and b for a, b in zip(sf.sb._cmp(f["rsi14"], "<", 30),
                                sf.sb._cmp(f["adx"], ">", 20))])

    base_cost = sf.COST
    m = sf.simulate(feats, "rsi_adx20", "pos20>0.85", K=4, steps_in=2,
                    steps_out=1, add_gap=5, sell_gap=5, add_mode="drop5",
                    max_hold=120, start=sf.START, end=sf.CUTOFF,
                    codes=codes, rank="dd120", cash_rate=0.02)
    eq = m["eq"]
    rets = [eq[i] / eq[i - 1] - 1 for i in range(1, len(eq))]
    rf = 0.02 / 244.0
    ex = [r - rf for r in rets]
    T = len(ex)
    mu = sum(ex) / T
    sd = math.sqrt(sum((x - mu) ** 2 for x in ex) / (T - 1))
    sr = mu / sd
    skew = sum((x - mu) ** 3 for x in ex) / T / sd ** 3
    kurt = sum((x - mu) ** 4 for x in ex) / T / sd ** 4
    var_sr = (1 - skew * sr + (kurt - 1) / 4 * sr * sr) / (T - 1)
    dsr = {}
    for n in N_LIST:
        e_max = math.sqrt(var_sr) * (
            (1 - GAMMA) * norm_ppf(1 - 1.0 / n)
            + GAMMA * norm_ppf(1 - 1.0 / (n * math.e)))
        z = (sr - e_max) * math.sqrt(T - 1) / math.sqrt(var_sr)
        dsr[str(n)] = round(norm_cdf(float(z)), 4)
    psr = round(norm_cdf(sr * math.sqrt(T - 1) / math.sqrt(var_sr)), 4)

    out = {
        "final": met(m),
        "sharpe": {
            "daily_sr": round(sr, 6),
            "annualized_sr": round(sr * math.sqrt(244), 4),
            "skew": round(skew, 4), "kurtosis": round(kurt, 4),
            "T": T, "PSR_vs_0": psr,
            "expected_max_sr": {str(n): round(
                math.sqrt(var_sr) * ((1 - GAMMA) * norm_ppf(1 - 1.0 / n)
                 + GAMMA * norm_ppf(1 - 1.0 / (n * math.e))), 6)
                for n in N_LIST},
            "DSR": dsr,
            "N_trials_note": "972 = Stage A 540 + Stage B 432; "
                             "does not include fusion/pro/refine, so 1200/5000 are conservative.",
        },
        "cost": {},
        "capacity": {},
    }

    for bp in (0, 10, 20, 30, 50):
        sf.COST = bp / 10000.0
        cm = sf.simulate(feats, "rsi_adx20", "pos20>0.85", K=4, steps_in=2,
                         steps_out=1, add_gap=5, sell_gap=5, add_mode="drop5",
                         max_hold=120, start=sf.START, end=sf.CUTOFF,
                         codes=codes, rank="dd120", cash_rate=0.02)
        out["cost"][str(bp)] = met(cm)
        print("cost", bp, out["cost"][str(bp)])
    sf.COST = base_cost

    # Capacity screen: assume v is in 100-share lots (Eastmoney/Tencent volume).
    # order shares = capital * weight / entry open; ADV20 = mean(v*100, 20 days).
    for cap in (1_000_000, 10_000_000, 100_000_000):
        for weight in (0.125, 0.25):
            pcts = []
            for t in m["trades_detail"]:
                c = t["code"]
                prow = [x for x in prices[c]["rows"] if x["d"] <= t["entry"]]
                if not prow:
                    continue
                i = len(prow) - 1
                if i < 20:
                    continue
                px = feats[c]["o"][feats[c]["dates"].index(t["entry"])]
                vols = [prow[j].get("v") or 0 for j in range(i - 19, i + 1)]
                adv = sum(vols) / 20.0 * 100.0
                if px <= 0 or adv <= 0:
                    continue
                pcts.append(cap * weight / px / adv)
            if pcts:
                pcts.sort()
                out["capacity"][f"{cap//10000}w_{weight}"] = {
                    "n": len(pcts),
                    "median_pct_adv": round(pcts[len(pcts) // 2], 5),
                    "p90_pct_adv": round(pcts[int(0.9 * len(pcts))], 5),
                    "max_pct_adv": round(pcts[-1], 5),
                    "n_gt_5pct": sum(1 for x in pcts if x > 0.05),
                    "n_gt_10pct": sum(1 for x in pcts if x > 0.10),
                }
                print("cap", cap, weight, out["capacity"][f"{cap//10000}w_{weight}"])
    out["capacity_note"] = ("v 按 100 份/手估算；未建模冲击成本、盘口、折溢价、"
                            "涨跌停和部分成交，只是订单/ADV 的粗略筛查。")

    with open(os.path.join(sf.OUT, "validation_extra.json"), "w",
              encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, default=str)
    print("saved validation_extra.json")
    print(json.dumps(out["sharpe"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

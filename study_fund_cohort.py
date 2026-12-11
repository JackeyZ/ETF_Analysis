"""Cohort test: at every month-end, apply a selection rule, build the equal
weight top-K basket, then measure that basket's forward return over
6m / 1y / 2y / 3y and its excess versus the equal-weight universe.

This is the right shape for "which metric + which index, held for how long":
selection happens once, then the basket is left alone for the whole horizon.
"""
import json
import math
import os
import statistics
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import study_fund_data as fd  # noqa: E402
import study_fund_events as se  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUT = fd.OUT
HORIZONS = [(125, "6m"), (250, "1y"), (500, "2y"), (750, "3y")]
OOS_START = "2024-01-01"
START = "2019-01-01"
COST = 0.001


def idx_of(dates, d):
    lo, hi = 0, len(dates) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if dates[mid] <= d:
            lo = mid + 1
        else:
            hi = mid - 1
    return hi if hi >= 0 else None


def month_ends(dates):
    return [d for i, d in enumerate(dates)
            if d >= START and (i + 1 == len(dates) or dates[i + 1][:7] != d[:7])]


def snap_at(feats, d):
    out = {}
    for c in fd.CODES:
        f = feats[c]
        i = idx_of(f["dates"], d)
        if i is None:
            continue
        out[c] = {"i": i, "dates": f["dates"],
                  **{k: f[k][i] for k in ("pe", "peg", "g_ttm", "div_yield",
                                          "pe_pct250", "pe_pct500", "pe_pct750",
                                          "cov", "upg", "tp_upside", "eps_g")}}
    return out


def pick(rule, snap, K):
    rows = []
    for c, s in snap.items():
        try:
            v = rule(s)
        except TypeError:
            v = None
        if v is not None and not (isinstance(v, float) and math.isnan(v)):
            rows.append((v, c))
    rows.sort(key=lambda x: -x[0])
    return [c for _, c in rows[:K]]


RULES = {
    "研报目标价空间>20%": lambda s: s["tp_upside"] if (s["tp_upside"] or -9) > 0.20 else None,
    "低估值+目标价>20%": lambda s: (s["tp_upside"]
                              if (s["pe_pct500"] or 2) < 0.5 and (s["tp_upside"] or -9) > 0.2
                              else None),
    "纯低PE": lambda s: -s["pe"] if s["pe"] and 0 < s["pe"] < 200 else None,
    "低PE+高股息": lambda s: (-s["pe"] if (s["div_yield"] or 0) >= 0.02
                           and s["pe"] and 0 < s["pe"] < 200 else None),
    "负增长反转": lambda s: -abs(s["g_ttm"]) if (s["g_ttm"] or 1) < 0 else None,
    "高增长": lambda s: s["g_ttm"] if (s["g_ttm"] or -9) > 0.25 else None,
    "PE分位30-60%": lambda s: (-abs((s["pe_pct500"] or -1) - 0.45)
                             if s["pe_pct500"] is not None and 0.30 <= s["pe_pct500"] <= 0.60
                             else None),
    "PE分位<30%": lambda s: -s["pe_pct500"] if (s["pe_pct500"] is not None
                                               and s["pe_pct500"] < 0.30) else None,
    "PE分位>70%": lambda s: s["pe_pct500"] if (s["pe_pct500"] is not None
                                              and s["pe_pct500"] > 0.70) else None,
    "覆盖30-85%+目标价": lambda s: (s["tp_upside"]
                              if 0.30 <= (s["cov"] or 0) <= 0.85
                              and (s["tp_upside"] or -9) > 0.2 else None),
    "预测增速>20%": lambda s: s["eps_g"] if (s["eps_g"] or -9) > 0.20 else None,
}


def composite(snap):
    cols = {"pe_pct500": (-1.0, None), "tp_upside": (1.2, None),
            "g_ttm": (0.5, 1.0), "div_yield": (0.4, None),
            "cov": (-0.6, None), "pe": (-0.6, None)}
    stats = {}
    for col in cols:
        vals = [s[col] for s in snap.values() if s[col] is not None]
        if len(vals) >= 5:
            stats[col] = (statistics.mean(vals), statistics.pstdev(vals) or 1.0)
    sc = {}
    for c, s in snap.items():
        z = {}
        for col, (sign, cap) in cols.items():
            if col not in stats or s[col] is None:
                continue
            x = sign * max(-3.0, min(3.0, (s[col] - stats[col][0]) / stats[col][1]))
            z[col] = min(x, cap) if cap is not None else x
        if len(z) >= 3:
            wsum = sum(abs(sign) for col, (sign, _) in cols.items() if col in z)
            sc[c] = sum(abs(cols[col][0]) * v for col, v in z.items()) / wsum
    return sc


def summarize(vals):
    n = len(vals)
    if n == 0:
        return None
    m = sum(vals) / n
    sd = statistics.pstdev(vals) if n > 1 else 0.0
    return {"n": n, "ann": m, "med": statistics.median(vals),
            "win": sum(1 for v in vals if v > 0) / n,
            "t": m / (sd / math.sqrt(n)) if sd else 0.0}


def main():
    feats = se.build()
    cal = sorted({d for c in fd.CODES for d in feats[c]["dates"] if d >= START})
    reb = month_ends(cal)
    print(f"rebalance dates: {len(reb)}  universe: {len(fd.CODES)}")

    rules = dict(RULES)
    rules["复合打分"] = None

    # full monthly grid + a non-overlapping subsample per horizon
    out = {}
    nonov = {}
    for K in (3, 5, 8):
        for name, rule in rules.items():
            key = f"{name}|K{K}"
            out[key] = {label: {"all": [], "train": [], "oos": [], "pool": [],
                                "codes": defaultdict(int)} for _, label in HORIZONS}
            nonov[key] = {label: [] for _, label in HORIZONS}
            for idx, d in enumerate(reb):
                snap = snap_at(feats, d)
                if rule is None:
                    sc = composite(snap)
                    picked = [c for c, _ in sorted(sc.items(), key=lambda x: -x[1])[:K]]
                else:
                    picked = pick(rule, snap, K)
                if not picked:
                    continue
                for h, label in HORIZONS:
                    rets, peers = [], []
                    for c in picked:
                        f = feats[c]
                        i = snap[c]["i"] if c in snap else idx_of(f["dates"], d)
                        r = se.fwd(f, i, h)
                        if r is None:
                            continue
                        rets.append(se.ann(r, h))
                    for c, s in snap.items():
                        r = se.fwd(feats[c], s["i"], h)
                        if r is not None:
                            peers.append(se.ann(r, h))
                    if len(rets) < max(2, K // 2):
                        continue
                    basket = sum(rets) / len(rets) - COST * 2
                    for c in picked:
                        out[key][label]["codes"][c] += 1
                    out[key][label]["all"].append(basket)
                    out[key][label]["pool"].append(sum(peers) / len(peers) if peers else 0)
                    seg = "oos" if d >= OOS_START else "train"
                    out[key][label][seg].append(basket)
                    step = max(1, round(h / 21))
                    if idx % step == 0:
                        nonov[key][label].append(
                            (basket, sum(peers) / len(peers) if peers else 0))
            for _, label in HORIZONS:
                rec = out[key][label]
                rec["summary"] = {
                    "all": summarize(rec["all"]),
                    "train": summarize(rec["train"]),
                    "oos": summarize(rec["oos"]),
                    "pool_mean": (sum(rec["pool"]) / len(rec["pool"])) if rec["pool"] else None,
                    "excess": (sum(rec["all"]) / len(rec["all"])
                               - sum(rec["pool"]) / len(rec["pool"]))
                    if rec["all"] and rec["pool"] else None,
                    "nonoverlap_excess": (
                        sum(b - p for b, p in nonov[key][label]) / len(nonov[key][label])
                        if nonov[key][label] else None),
                    "nonoverlap_n": len(nonov[key][label]),
                    "top_codes": sorted(rec["codes"].items(), key=lambda x: -x[1])[:6],
                }
                rec["codes"] = dict(rec["codes"])

    # report
    for label in ("6m", "1y", "2y", "3y"):
        rows = []
        for key, v in out.items():
            s = v[label]["summary"]
            if s["all"] and s["all"]["n"] >= 24:
                rows.append((s["all"]["ann"], key, s))
        rows.sort(key=lambda x: -x[0])
        print(f"\n=== 组合买入后持有 {label}（年化，含双边成本10bp）===")
        pool = next((v[label]["summary"]["pool_mean"] for v in out.values()
                     if v[label]["summary"]["pool_mean"]), None)
        if pool is not None:
            print(f"  全池等权基准: {pool:+7.2%}")
        for _, key, s in rows[:12]:
            no = s.get("nonoverlap_excess")
            print(f"  {key:26s} 年化 {s['all']['ann']:+7.2%} 超额 {s['excess']:+7.2%} "
                  f"训练 {s['train']['ann'] if s['train'] else float('nan'):+7.2%} "
                  f"样本外 {s['oos']['ann'] if s['oos'] else float('nan'):+7.2%} "
                  f"非重叠超额 {no:+7.2%} (n={s['nonoverlap_n']})"
                  if no is not None else
                  f"  {key:26s} 年化 {s['all']['ann']:+7.2%} 超额 {s['excess']:+7.2%}")

    with open(os.path.join(OUT, "fund_cohort.json"), "w", encoding="utf-8") as fp:
        json.dump(out, fp, ensure_ascii=False)


if __name__ == "__main__":
    main()

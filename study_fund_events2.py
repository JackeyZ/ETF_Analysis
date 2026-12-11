"""Fundamental event study, regime-neutral edition.

For every ETF and every entry date we compute the forward return over
h = 125/250/500/750 trading days (6m/1y/2y/3y), annualise it, and also compute
the EXCESS annualised return versus the equal-weight average of all ETFs
entered on the same date.  Excess strips out the market regime (2024-2026 was a
bull market for growth, 2019-2023 was not), so a signal that only looks good
because it was sampled in a bull window cannot fake a high score.

Signal at close d -> entry next open -> exit close d+h.  All features causal.
TRAIN 2019-01-01..2023-12-31, OOS 2024-01-01..2026-12-10.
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
OOS_START = se.OOS_START
STRIDE = 5
MIN_N = 80


def summarize(rets):
    n = len(rets)
    if n == 0:
        return None
    mean = sum(rets) / n
    sd = statistics.pstdev(rets) if n > 1 else 0.0
    t = mean / (sd / math.sqrt(n)) if sd and n > 1 else 0.0
    return {"n": n, "ann": mean, "med": statistics.median(rets),
            "win": sum(1 for r in rets if r > 0) / n, "sd": sd, "t": t}


def panel(feats):
    """rows: (date, code, {h: (ret, ann)}) + per-date cross-sectional mean ann."""
    rows = []
    for code in fd.CODES:
        f = feats[code]
        n = len(f["c"])
        for h, _ in HORIZONS:
            for i in range(0, n - h - 1, STRIDE):
                r = se.fwd(f, i, h)
                if r is None:
                    continue
                a = se.ann(r, h)
                if a is None:
                    continue
                rows.append({"d": f["dates"][i], "code": code, "h": h,
                             "i": i, "ret": r, "ann": a})
    # cross-sectional mean per (date, h)
    agg = defaultdict(list)
    for r in rows:
        agg[(r["d"], r["h"])].append(r["ann"])
    mean = {k: sum(v) / len(v) for k, v in agg.items()}
    for r in rows:
        r["exc"] = r["ann"] - mean[(r["d"], r["h"])]
        r["n_peers"] = len(agg[(r["d"], r["h"])])
    return rows


def bucket_table(rows, feats, bucket_fn, h, min_peer=6):
    """Bucket a signal function over the panel for one horizon."""
    acc = defaultdict(lambda: defaultdict(list))
    for r in rows:
        if r["h"] != h or r["n_peers"] < min_peer:
            continue
        f = feats[r["code"]]
        b = bucket_fn(f, r["i"])
        if b is None:
            continue
        seg = "oos" if r["d"] >= OOS_START else "train"
        acc[b]["ann"].append(r["ann"])
        acc[b]["exc"].append(r["exc"])
        acc[b][seg + "_ann"].append(r["ann"])
        acc[b][seg + "_exc"].append(r["exc"])
    res = {}
    for b, v in acc.items():
        res[b] = {"all_ann": summarize(v["ann"]), "all_exc": summarize(v["exc"]),
                  "train_ann": summarize(v["train_ann"]),
                  "train_exc": summarize(v["train_exc"]),
                  "oos_ann": summarize(v["oos_ann"]),
                  "oos_exc": summarize(v["oos_exc"])}
    return res


def metric_buckets():
    pct = [("0-10%", 0.0, 0.10), ("10-30%", 0.10, 0.30), ("30-50%", 0.30, 0.50),
           ("50-70%", 0.50, 0.70), ("70-90%", 0.70, 0.90), ("90-100%", 0.90, 1.01)]
    return {
        "PE分位(1年)": [("0-10%", 0.0, 0.10), ("10-30%", 0.10, 0.30),
                    ("30-50%", 0.30, 0.50), ("50-70%", 0.50, 0.70),
                    ("70-90%", 0.70, 0.90), ("90-100%", 0.90, 1.01)],
        "PE分位(2年)": pct,
        "绝对PE": [("<10", 0, 10), ("10-15", 10, 15), ("15-25", 15, 25),
                ("25-40", 25, 40), (">40", 40, 1e9)],
        "PEG": [("<0.5", -1e9, 0.5), ("0.5-1", 0.5, 1.0), ("1-1.5", 1.0, 1.5),
                ("1.5-2", 1.5, 2.0), (">2", 2.0, 1e9)],
        "净利润增速": [("<0", -1e9, 0), ("0-10%", 0, 0.10), ("10-25%", 0.10, 0.25),
                  ("25-50%", 0.25, 0.50), (">50%", 0.50, 1e9)],
        "股息率": [("<1%", -1e9, 0.01), ("1-2%", 0.01, 0.02),
                ("2-3.5%", 0.02, 0.035), (">3.5%", 0.035, 1e9)],
        "研报覆盖度": [("<30%", -1e9, 0.30), ("30-60%", 0.30, 0.60),
                  ("60-85%", 0.60, 0.85), (">85%", 0.85, 1e9)],
        "评级净变动": [("净下调", -1e9, -0.05), ("中性", -0.05, 0.05),
                  ("净上调", 0.05, 1e9)],
        "目标价空间": [("<0%", -1e9, 0), ("0-15%", 0, 0.15),
                  ("15-30%", 0.15, 0.30), (">30%", 0.30, 1e9)],
        "盈利预测增速": [("<0", -1e9, 0), ("0-15%", 0, 0.15),
                   ("15-30%", 0.15, 0.30), (">30%", 0.30, 1e9)],
    }


COLUMN = {"PE分位(1年)": "pe_pct250", "PE分位(2年)": "pe_pct500",
          "绝对PE": "pe", "PEG": "peg", "净利润增速": "g_ttm",
          "股息率": "div_yield", "研报覆盖度": "cov", "评级净变动": "upg",
          "目标价空间": "tp_upside", "盈利预测增速": "eps_g"}


def combo_rules():
    def lt(a, b):
        return a is not None and a < b

    def gt(a, b):
        return a is not None and a > b

    return {
        "低估值+正增长": lambda f, i: lt(f["pe_pct500"][i], 0.40) and gt(f["g_ttm"][i], 0),
        "低估值+高增长": lambda f, i: lt(f["pe_pct500"][i], 0.40) and gt(f["g_ttm"][i], 0.15),
        "PEG<1": lambda f, i: lt(f["peg"][i], 1.0) and gt(f["g_ttm"][i], 0),
        "PEG<1.2": lambda f, i: lt(f["peg"][i], 1.2) and gt(f["g_ttm"][i], 0),
        "高股息+低估值": lambda f, i: gt(f["div_yield"][i], 0.025) and lt(f["pe_pct500"][i], 0.40),
        "高股息+正增长": lambda f, i: gt(f["div_yield"][i], 0.02) and gt(f["g_ttm"][i], 0),
        "低估值+目标价空间>20%": lambda f, i: lt(f["pe_pct500"][i], 0.50) and gt(f["tp_upside"][i], 0.20),
        "正增长+目标价空间>20%": lambda f, i: gt(f["g_ttm"][i], 0.10) and gt(f["tp_upside"][i], 0.20),
        "净上调": lambda f, i: gt(f["upg"][i], 0.05),
        "低估值+净上调": lambda f, i: lt(f["pe_pct500"][i], 0.50) and gt(f["upg"][i], 0.05),
        "高估值+高增长": lambda f, i: gt(f["pe_pct500"][i], 0.70) and gt(f["g_ttm"][i], 0.25),
        "低估值(极值)": lambda f, i: lt(f["pe_pct500"][i], 0.10),
        "高估值(极值)": lambda f, i: gt(f["pe_pct500"][i], 0.90),
    }


def fmt(s):
    if not s:
        return "      -      "
    return f"{s['ann']:+7.2%} t={s['t']:+5.2f} n={s['n']:5d}"


def main():
    feats = se.build()
    rows = panel(feats)
    print(f"panel rows: {len(rows)}")
    tables = metric_buckets()
    result = {"horizons": dict(HORIZONS), "positive_win": {}, "metrics": {},
              "combos": {}, "by_code": {}, "excess_by_code": {}}

    for h, label in HORIZONS:
        print(f"\n=== 持有 {label}：按指标分桶的【超额年化】(相对同日全池等权) ===")
        result["metrics"][label] = {}
        for name, bins in tables.items():
            col = COLUMN[name]

            def fn(f, i, col=col, bins=bins):
                v = f[col][i]
                if v is None:
                    return None
                for b, lo, hi in bins:
                    if lo <= v < hi:
                        return b
                return None

            t = bucket_table(rows, feats, fn, h)
            result["metrics"][label][name] = {
                b: {k: (None if v is None else {kk: vv for kk, vv in v.items()})
                    for k, v in s.items()}
                for b, s in t.items()}
            print(f"  [{name}]")
            for b in [x[0] for x in bins]:
                s = t.get(b)
                if not s or not s["all_exc"]:
                    continue
                print(f"    {b:10s} 超额 {fmt(s['all_exc'])} | "
                      f"训练 {fmt(s['train_exc'])} | 样本外 {fmt(s['oos_exc'])} | "
                      f"绝对 {s['all_ann']['ann']:+7.2%}")

        print(f"  [组合条件]")
        result["combos"][label] = {}
        for name, rule in combo_rules().items():
            t = bucket_table(rows, feats, lambda f, i, r=rule: "hit" if r(f, i) else None, h)
            s = t.get("hit")
            if not s or not s["all_exc"]:
                continue
            result["combos"][label][name] = s
            print(f"    {name:22s} 超额 {fmt(s['all_exc'])} | "
                  f"训练 {fmt(s['train_exc'])} | 样本外 {fmt(s['oos_exc'])} | "
                  f"绝对 {s['all_ann']['ann']:+7.2%} 胜率{s['all_ann']['win']:.1%}")

    # per-code: absolute and excess, by horizon
    for h, label in HORIZONS:
        agg = defaultdict(lambda: {"ann": [], "exc": [], "oos": [], "oos_exc": []})
        for r in rows:
            if r["h"] != h or r["n_peers"] < 6:
                continue
            agg[r["code"]]["ann"].append(r["ann"])
            agg[r["code"]]["exc"].append(r["exc"])
            if r["d"] >= OOS_START:
                agg[r["code"]]["oos"].append(r["ann"])
                agg[r["code"]]["oos_exc"].append(r["exc"])
        result["by_code"][label] = {
            c: {"all": summarize(v["ann"]), "exc": summarize(v["exc"]),
                "oos": summarize(v["oos"]), "oos_exc": summarize(v["oos_exc"])}
            for c, v in agg.items()}
        ranked = sorted(((result["by_code"][label][c]["exc"] or {}).get("ann", -9), c)
                        for c in agg)
        print(f"\n=== 各标的历史平均【超额年化】 {label}（正=长期跑赢全池） ===")
        for x, c in reversed(ranked):
            d = result["by_code"][label][c]
            print(f"  {fd.NAMES[c]:18s} 超额 {x:+7.2%} 绝对 {d['all']['ann']:+7.2%} "
                  f"样本外超额 {(d['oos_exc'] or {}).get('ann', float('nan')):+7.2%}")

    with open(os.path.join(OUT, "fund_events2.json"), "w", encoding="utf-8") as fp:
        json.dump(result, fp, ensure_ascii=False)


if __name__ == "__main__":
    main()

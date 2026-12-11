"""Fundamental event study: which valuation / earnings / analyst condition on
which index earns the highest annualised return over 6m, 1y, 2y, 3y holds.

Design notes
  * Signal at close of day d; entry at next open; exit at close of d+h.
  * h = 125 / 250 / 500 / 750 trading days -> 0.5 / 1 / 2 / 3 years.
  * Annualised = (1+r)^(252/h)-1.
  * Samples every STRIDE trading days; the non-overlapping subsample
    (i % h == 0) is reported as a sanity check because overlapping windows
    inflate t-stats.
  * Every feature is causal (see study_fund_data.py).
  * TRAIN 2019-01-01..2023-12-31, OOS 2024-01-01..2026-12-10.
"""
import json
import math
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import study_fund_data as fd  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUT = fd.OUT
HORIZONS = [(125, "6m"), (250, "1y"), (500, "2y"), (750, "3y")]
TRAIN_END = "2023-12-31"
OOS_START = "2024-01-01"
STRIDE = 5
MIN_PCT_OBS = 250
MIN_N = 100


# --------------------------------------------------------------------------- #
# features
# --------------------------------------------------------------------------- #
def rolling_pct(vals, win, min_obs, positive=False):
    out = [None] * len(vals)
    hist = []
    for i, v in enumerate(vals):
        if v is not None and (not positive or v > 0):
            hist.append(v)
        if i + 1 >= min_obs:
            window = hist[-win:] if len(hist) > win else hist
            if v is None or len(window) < min_obs or (positive and v <= 0):
                out[i] = None
            else:
                out[i] = sum(1 for x in window if x <= v) / len(window)
    return out


def carry(dates, rows, keys):
    fmap = {r["d"]: r for r in rows}
    last = {}
    out = {k: [] for k in keys}
    for d in dates:
        r = fmap.get(d)
        if r:
            for k in keys:
                if r.get(k) is not None:
                    last[k] = r[k]
        for k in keys:
            out[k].append(last.get(k))
    return out


def build():
    prices = fd.fetch_prices()
    pit = fd.load_pit()
    ana = fd.load_analyst()
    feats = {}
    for code in fd.CODES:
        rows = prices[code]["rows"]
        dates = [r["d"] for r in rows]
        f = {"o": [r["o"] for r in rows], "c": [r["c"] for r in rows],
             "h": [r["h"] for r in rows], "l": [r["l"] for r in rows]}
        keys = ("pe", "pb", "ps", "div_yield", "g_ttm", "g_deduct", "peg")
        f.update(carry(dates, pit.get(code, []), keys))
        # etf_daily stores growth and dividend yield in PERCENT units
        for k in ("div_yield", "g_ttm", "g_deduct"):
            f[k] = [v / 100.0 if v is not None else None for v in f[k]]
        f["pe_pct250"] = rolling_pct(f["pe"], 250, MIN_PCT_OBS, positive=True)
        f["pe_pct500"] = rolling_pct(f["pe"], 500, MIN_PCT_OBS, positive=True)
        f["pe_pct750"] = rolling_pct(f["pe"], 750, 300, positive=True)
        arows = ana.get(code) or []
        ad = [r["d"] for r in arows]
        for k in ("cov", "upg", "tp_upside", "eps_g"):
            series, j, last = [], 0, None
            for d in dates:
                while j < len(ad) and ad[j] <= d:
                    last = arows[j].get(k)
                    j += 1
                series.append(last)
            f[k] = series
        feats[code] = {"dates": dates, **f}
    return feats


# --------------------------------------------------------------------------- #
# event table
# --------------------------------------------------------------------------- #
def ann(r, h):
    if r is None or r <= -1:
        return None
    return (1 + r) ** (252.0 / h) - 1


def fwd(f, i, h):
    n = len(f["c"])
    if i + h >= n:
        return None
    entry = f["o"][i + 1]
    exit_ = f["c"][i + h]
    if not entry or not exit_:
        return None
    return exit_ / entry - 1


def bucket_defs():
    pct_bins = [
        ("<10%", lambda v: v < 0.10),
        ("10-30%", lambda v: 0.10 <= v < 0.30),
        ("30-50%", lambda v: 0.30 <= v < 0.50),
        ("50-70%", lambda v: 0.50 <= v < 0.70),
        ("70-90%", lambda v: 0.70 <= v < 0.90),
        (">90%", lambda v: v >= 0.90),
    ]
    return {
        "pe_pct250": pct_bins,
        "pe_pct500": pct_bins,
        "pe": [
            ("<10", lambda v: v < 10),
            ("10-15", lambda v: 10 <= v < 15),
            ("15-25", lambda v: 15 <= v < 25),
            ("25-40", lambda v: 25 <= v < 40),
            (">40", lambda v: v >= 40),
        ],
        "peg": [
            ("<0.5", lambda v: v < 0.5),
            ("0.5-1", lambda v: 0.5 <= v < 1.0),
            ("1-1.5", lambda v: 1.0 <= v < 1.5),
            ("1.5-2", lambda v: 1.5 <= v < 2.0),
            (">2", lambda v: v >= 2.0),
        ],
        "g_ttm": [
            ("<0", lambda v: v < 0),
            ("0-10%", lambda v: 0 <= v < 0.10),
            ("10-25%", lambda v: 0.10 <= v < 0.25),
            ("25-50%", lambda v: 0.25 <= v < 0.50),
            (">50%", lambda v: v >= 0.50),
        ],
        "div_yield": [
            ("<1%", lambda v: v < 0.01),
            ("1-2%", lambda v: 0.01 <= v < 0.02),
            ("2-3.5%", lambda v: 0.02 <= v < 0.035),
            (">3.5%", lambda v: v >= 0.035),
        ],
        "cov": [
            ("<30%", lambda v: v < 0.30),
            ("30-60%", lambda v: 0.30 <= v < 0.60),
            ("60-85%", lambda v: 0.60 <= v < 0.85),
            (">85%", lambda v: v >= 0.85),
        ],
        "upg": [
            ("净下调", lambda v: v < -0.05),
            ("中性", lambda v: -0.05 <= v <= 0.05),
            ("净上调", lambda v: v > 0.05),
        ],
        "tp_upside": [
            ("<0%", lambda v: v < 0),
            ("0-15%", lambda v: 0 <= v < 0.15),
            ("15-30%", lambda v: 0.15 <= v < 0.30),
            (">30%", lambda v: v >= 0.30),
        ],
        "eps_g": [
            ("<0", lambda v: v < 0),
            ("0-15%", lambda v: 0 <= v < 0.15),
            ("15-30%", lambda v: 0.15 <= v < 0.30),
            (">30%", lambda v: v >= 0.30),
        ],
    }


def combo_defs():
    def lt(a, b):
        return a is not None and a < b

    def gt(a, b):
        return a is not None and a > b

    return {
        "低估值+高增长 (pe_pct250<30 & g_ttm>15%)":
            lambda f, i: lt(f["pe_pct250"][i], 0.30) and gt(f["g_ttm"][i], 0.15),
        "低估值+正增长 (pe_pct250<30 & g_ttm>0)":
            lambda f, i: lt(f["pe_pct250"][i], 0.30) and gt(f["g_ttm"][i], 0),
        "PEG<1 (peg<1 & g_ttm>0)":
            lambda f, i: lt(f["peg"][i], 1.0) and gt(f["g_ttm"][i], 0),
        "PEG<0.8":
            lambda f, i: lt(f["peg"][i], 0.8) and gt(f["g_ttm"][i], 0),
        "低估值+净上调 (pe_pct250<40 & upg>0.05)":
            lambda f, i: lt(f["pe_pct250"][i], 0.40) and gt(f["upg"][i], 0.05),
        "低估值+目标价空间>20%":
            lambda f, i: lt(f["pe_pct250"][i], 0.40) and gt(f["tp_upside"][i], 0.20),
        "低估值+预测增速>20%":
            lambda f, i: lt(f["pe_pct250"][i], 0.40) and gt(f["eps_g"][i], 0.20),
        "高股息+低估值 (dy>3% & pe_pct250<40)":
            lambda f, i: gt(f["div_yield"][i], 0.03) and lt(f["pe_pct250"][i], 0.40),
        "高估值+高增长 (pe_pct250>70 & g_ttm>25%)":
            lambda f, i: gt(f["pe_pct250"][i], 0.70) and gt(f["g_ttm"][i], 0.25),
        "低PEG+净上调 (peg<1.2 & upg>0.05)":
            lambda f, i: lt(f["peg"][i], 1.2) and gt(f["upg"][i], 0.05),
        "低估值+高股息 (pe_pct250<30 & dy>2%)":
            lambda f, i: lt(f["pe_pct250"][i], 0.30) and gt(f["div_yield"][i], 0.02),
    }


def summarize(rets):
    n = len(rets)
    if n == 0:
        return None
    mean = sum(rets) / n
    sd = statistics.pstdev(rets) if n > 1 else 0.0
    t = mean / (sd / math.sqrt(n)) if sd and n > 1 else 0.0
    return {"n": n, "ann": mean, "med": statistics.median(rets),
            "win": sum(1 for r in rets if r > 0) / n, "sd": sd, "t": t}


def run_events(feats):
    buckets = bucket_defs()
    combos = combo_defs()
    keys = list(buckets)
    pooled = {h: {k: {b: {"train": [], "oos": []} for b, _ in v}
                  for k, v in buckets.items()} for h, _ in HORIZONS}
    combo_pool = {h: {c: {"train": [], "oos": []} for c in combos}
                  for h, _ in HORIZONS}
    nonov = {h: {k: {b: {"train": [], "oos": []} for b, _ in v}
                 for k, v in buckets.items()} for h, _ in HORIZONS}
    by_code = {h: {} for h, _ in HORIZONS}

    for code in fd.CODES:
        f = feats[code]
        n = len(f["c"])
        for h, _ in HORIZONS:
            code_rets = {"train": [], "oos": []}
            for i in range(0, n - h - 1, STRIDE):
                r = fwd(f, i, h)
                a = ann(r, h) if r is not None else None
                if a is None:
                    continue
                d = f["dates"][i]
                seg = "oos" if d >= OOS_START else "train"
                code_rets[seg].append(a)
                for key in keys:
                    v = f[key][i]
                    if v is None:
                        continue
                    for b, fn in buckets[key]:
                        if fn(v):
                            pooled[h][key][b][seg].append(a)
                            if i % h == 0:
                                nonov[h][key][b][seg].append(a)
                for name, fn in combos.items():
                    if fn(f, i):
                        combo_pool[h][name][seg].append(a)
            by_code[h][code] = code_rets

    res = {"horizons": dict(HORIZONS), "stride": STRIDE,
           "universe": [{"code": c, "name": fd.NAMES[c], "group": fd.GROUP[c]}
                        for c in fd.CODES],
           "metrics": {}, "combos": {}, "by_code": {}}

    for h, label in HORIZONS:
        res["metrics"][label] = {}
        for key in keys:
            res["metrics"][label][key] = {}
            for b, _ in buckets[key]:
                tr = summarize(pooled[h][key][b]["train"])
                oo = summarize(pooled[h][key][b]["oos"])
                alls = summarize(pooled[h][key][b]["train"] + pooled[h][key][b]["oos"])
                nv = summarize(nonov[h][key][b]["train"] + nonov[h][key][b]["oos"])
                if alls:
                    res["metrics"][label][key][b] = {
                        "all": alls, "train": tr, "oos": oo,
                        "nonoverlap": nv}
        res["combos"][label] = {}
        for name in combos:
            tr = summarize(combo_pool[h][name]["train"])
            oo = summarize(combo_pool[h][name]["oos"])
            alls = summarize(combo_pool[h][name]["train"] + combo_pool[h][name]["oos"])
            if alls:
                res["combos"][label][name] = {"all": alls, "train": tr, "oos": oo}
        res["by_code"][label] = {
            c: {"all": summarize(v["train"] + v["oos"]),
                "train": summarize(v["train"]), "oos": summarize(v["oos"])}
            for c, v in by_code[h].items()}
    return res


def fmt(s):
    if not s:
        return "     -    "
    return (f"{s['ann']:8.2%} 胜率{s['win']:5.1%} n={s['n']:5d} "
            f"t={s['t']:5.2f}")


def print_events(res):
    for label in ("6m", "1y", "2y", "3y"):
        print(f"\n=== 持有期 {label} ===")
        for key, row in res["metrics"][label].items():
            print(f"  [{key}]")
            for b, s in row.items():
                print(f"    {b:10s} 全样本 {fmt(s['all'])} | "
                      f"训练 {fmt(s['train'])} | 样本外 {fmt(s['oos'])}")
        print("  [组合条件]")
        for name, s in res["combos"][label].items():
            print(f"    {name:32s} 全样本 {fmt(s['all'])} | "
                  f"训练 {fmt(s['train'])} | 样本外 {fmt(s['oos'])}")


def print_ranking(res, horizon="2y", min_n=MIN_N, top=15):
    rows = []
    for key, buckets in res["metrics"][horizon].items():
        for b, s in buckets.items():
            a = s["all"]
            if a["n"] < min_n:
                continue
            rows.append((a["ann"], f"{key} {b}", s))
    rows.sort(key=lambda x: -x[0])
    print(f"\n### {horizon} 年化排名（n>={min_n}）")
    for _, name, s in rows[:top]:
        print(f"  {name:22s} 全样本 {fmt(s['all'])} | "
              f"训练 {fmt(s['train'])} | 样本外 {fmt(s['oos'])}")
    print("  ... 最差：")
    for _, name, s in rows[-5:]:
        print(f"  {name:22s} 全样本 {fmt(s['all'])} | "
              f"训练 {fmt(s['train'])} | 样本外 {fmt(s['oos'])}")


def print_best_code(res, label="2y"):
    rows = []
    for c, s in res["by_code"][label].items():
        a = s["all"]
        if a and a["n"] >= 60:
            rows.append((a["ann"], c, s))
    rows.sort(key=lambda x: -x[0])
    print(f"\n### 各标的持有 {label} 年化（无条件买入）")
    for _, c, s in rows[:12]:
        print(f"  {fd.NAMES[c]:20s} 全样本 {fmt(s['all'])} | 样本外 {fmt(s['oos'])}")


def main():
    feats = build()
    res = run_events(feats)
    with open(os.path.join(OUT, "fund_events.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False)
    print_events(res)
    for h in ("6m", "1y", "2y", "3y"):
        print_ranking(res, h)
    for h in ("1y", "2y", "3y"):
        print_best_code(res, h)


if __name__ == "__main__":
    main()

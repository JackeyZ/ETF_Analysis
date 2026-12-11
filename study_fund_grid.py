"""Per-index x per-signal forward annualised returns.

Answers "which metric on which index, held 6m/1y/2y/3y" directly.  For every
ETF and every signal bucket we average the annualised forward return of all
entry dates where the signal was true, and also the excess versus the
equal-weight universe on the same date.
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
STRIDE = 5
MIN_N = 20

SIGNALS = {
    "净利负增长": lambda f, i: (f["g_ttm"][i] is not None and f["g_ttm"][i] < 0),
    "净利增速0-10%": lambda f, i: (f["g_ttm"][i] is not None and 0 <= f["g_ttm"][i] < 0.10),
    "净利增速>25%": lambda f, i: (f["g_ttm"][i] is not None and f["g_ttm"][i] >= 0.25),
    "绝对PE<15": lambda f, i: (f["pe"][i] is not None and 0 < f["pe"][i] < 15),
    "绝对PE>40": lambda f, i: (f["pe"][i] is not None and f["pe"][i] > 40),
    "绝对PE<40": lambda f, i: (f["pe"][i] is not None and 0 < f["pe"][i] < 40),
    "PE分位2Y<70%": lambda f, i: (f["pe_pct500"][i] is not None
                                 and f["pe_pct500"][i] < 0.70),
    "PE分位2Y 30-60%": lambda f, i: (f["pe_pct500"][i] is not None
                                     and 0.30 <= f["pe_pct500"][i] <= 0.60),
    "PE分位2Y >80%": lambda f, i: (f["pe_pct500"][i] is not None
                                   and f["pe_pct500"][i] > 0.80),
    "PEG 0.5-1": lambda f, i: (f["peg"][i] is not None and 0.5 <= f["peg"][i] < 1.0),
    "股息率>2.5%": lambda f, i: (f["div_yield"][i] is not None
                                 and f["div_yield"][i] >= 0.025),
    "目标价空间>30%": lambda f, i: (f["tp_upside"][i] is not None
                                  and f["tp_upside"][i] > 0.30),
    "目标价空间<0": lambda f, i: (f["tp_upside"][i] is not None
                                 and f["tp_upside"][i] < 0),
    "覆盖度60-85%": lambda f, i: (f["cov"][i] is not None and 0.60 <= f["cov"][i] <= 0.85),
    "覆盖度>85%": lambda f, i: (f["cov"][i] is not None and f["cov"][i] > 0.85),
    "预测增速>30%": lambda f, i: (f["eps_g"][i] is not None and f["eps_g"][i] > 0.30),
}


def summarize(vals):
    n = len(vals)
    if n < MIN_N:
        return None
    m = sum(vals) / n
    sd = statistics.pstdev(vals) if n > 1 else 0
    return {"n": n, "ann": m, "win": sum(1 for v in vals if v > 0) / n,
            "t": m / (sd / math.sqrt(n)) if sd else 0.0}


def main():
    feats = se.build()
    # cross-sectional mean per (date, h)
    peer = defaultdict(list)
    for c in fd.CODES:
        f = feats[c]
        for h, _ in HORIZONS:
            for i in range(0, len(f["c"]) - h - 1, 1):
                r = se.fwd(f, i, h)
                if r is not None:
                    peer[(f["dates"][i], h)].append(se.ann(r, h))
    pm = {k: sum(v) / len(v) for k, v in peer.items()}

    grid = {label: [] for _, label in HORIZONS}
    for c in fd.CODES:
        f = feats[c]
        n = len(f["c"])
        for name, sig in SIGNALS.items():
            for h, label in HORIZONS:
                anns, exs, tr, oo = [], [], [], []
                for i in range(0, n - h - 1, STRIDE):
                    if not sig(f, i):
                        continue
                    r = se.fwd(f, i, h)
                    if r is None:
                        continue
                    a = se.ann(r, h)
                    anns.append(a)
                    exs.append(a - pm[(f["dates"][i], h)])
                    (oo if f["dates"][i] >= OOS_START else tr).append(a)
                s = summarize(anns)
                if not s:
                    continue
                grid[label].append({
                    "code": c, "name": fd.NAMES[c], "signal": name, **s,
                    "excess": sum(exs) / len(exs),
                    "train": (sum(tr) / len(tr)) if tr else None,
                    "oos": (sum(oo) / len(oo)) if oo else None,
                    "episodes": round(s["n"] * STRIDE / h, 2)})
    for label in grid:
        grid[label].sort(key=lambda x: -x["excess"])

    with open(os.path.join(OUT, "fund_grid.json"), "w", encoding="utf-8") as fp:
        json.dump(grid, fp, ensure_ascii=False)

    for label in ("6m", "1y", "2y", "3y"):
        print(f"\n=== {label}：指标 x 指数，按超额年化排序（n>={MIN_N}）===")
        for r in grid[label][:18]:
            print(f"  {r['name']:18s} {r['signal']:14s} 年化 {r['ann']:+7.2%} "
                  f"超额 {r['excess']:+6.2%} 胜率 {r['win']:5.1%} n={r['n']:4d} "
                  f"独立期={r['episodes']:.1f} 训练={_p(r['train'])} 样本外={_p(r['oos'])}")
        print("  --- 最差 6 个 ---")
        for r in grid[label][-6:]:
            print(f"  {r['name']:18s} {r['signal']:14s} 年化 {r['ann']:+7.2%} "
                  f"超额 {r['excess']:+6.2%} 胜率 {r['win']:5.1%} n={r['n']:4d} "
                  f"独立期={r['episodes']:.1f} 训练={_p(r['train'])} 样本外={_p(r['oos'])}")


def _p(v):
    return "   -   " if v is None else f"{v:+6.1%}"


if __name__ == "__main__":
    main()

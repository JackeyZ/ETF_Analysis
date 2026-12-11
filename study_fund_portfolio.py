"""Portfolio backtest of fundamental ETF selection.

Rules tested (all chosen on TRAIN 2019-2023, then reported on OOS 2024-2026):
  A  目标价空间   : rank by analyst target-price upside, need >20%
  B  低估值+目标价: pe_pct500<50% AND tp_upside>20%, rank by upside
  C  价值+股息    : div_yield>=2%, rank by absolute PE ascending
  D  负增长反转   : g_ttm<0, rank by most negative g_ttm
  E  复合打分     : z(-pe_pct500)+z(tp_upside)+z(g_ttm clip)+z(div_yield)-z(cov)
  F  低覆盖+上调  : 30%<=cov<=85% and tp_upside>20%, rank by upside

Mechanics: signal at month-end close, buy next open, equal weight top K,
rebalance monthly, 10 bps per side, idle cash 2% p.a.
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
COST = 0.001
CASH = 0.02
TRAIN_END = "2023-12-31"
OOS_START = "2024-01-01"
START = "2019-01-01"


# --------------------------------------------------------------------------- #
def month_ends(dates, start=START):
    out = []
    for i, d in enumerate(dates):
        if d < start:
            continue
        if i + 1 == len(dates) or dates[i + 1][:7] != d[:7]:
            out.append(d)
    return out


def idx_of(dates, d):
    lo, hi = 0, len(dates) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if dates[mid] <= d:
            lo = mid + 1
        else:
            hi = mid - 1
    return hi if hi >= 0 else None


def zscore(vals):
    vals = [v for v in vals if v is not None]
    if len(vals) < 3:
        return {}
    m = sum(vals) / len(vals)
    sd = statistics.pstdev(vals) or 1.0
    return {"m": m, "sd": sd}


def panel_at(feats, codes, d):
    """Cross-sectional snapshot: code -> feature dict at date d."""
    snap = {}
    for c in codes:
        f = feats[c]
        i = idx_of(f["dates"], d)
        if i is None:
            continue
        snap[c] = {"i": i, "date": f["dates"][i],
                   **{k: (f[k][i] if k in f else None) for k in
                      ("pe", "peg", "g_ttm", "g_deduct", "div_yield", "pb",
                       "ps", "pe_pct250", "pe_pct500", "pe_pct750", "cov",
                       "upg", "tp_upside", "eps_g")}}
    return snap


def select(snap, rule, K):
    rows = []
    for c, s in snap.items():
        v = rule(s)
        if v is not None:
            rows.append((v, c))
    rows.sort(key=lambda x: -x[0])
    return [c for _, c in rows[:K]]


RULES = {
    "A_目标价空间": lambda s: s["tp_upside"] if (s["tp_upside"] or -9) > 0.20 else None,
    "B_低估值+目标价": lambda s: (s["tp_upside"]
                             if (s["pe_pct500"] or 2) < 0.50 and (s["tp_upside"] or -9) > 0.20
                             else None),
    "C_价值+股息": lambda s: (-s["pe"] if (s["div_yield"] or 0) >= 0.02
                           and s["pe"] and s["pe"] > 0 else None),
    "D_负增长反转": lambda s: (-abs(s["g_ttm"]) if (s["g_ttm"] or 1) < 0 else None),
    "F_低覆盖+上调": lambda s: (s["tp_upside"]
                            if 0.30 <= (s["cov"] or 0) <= 0.85
                            and (s["tp_upside"] or -9) > 0.20 else None),
    "G_纯低PE": lambda s: (-s["pe"] if s["pe"] and s["pe"] > 0 else None),
    "H_高增长": lambda s: s["g_ttm"] if (s["g_ttm"] or -9) > 0.25 else None,
}


def composite_rule(snap):
    """Cross-sectional z-score blend, computed inside the snapshot."""
    keys = {"pe_pct": (-1, "pe_pct500"), "tp": (1, "tp_upside"),
            "g": (1, "g_ttm"), "dy": (1, "div_yield"),
            "cov": (-1, "cov"), "pe": (-1, "pe")}
    stats = {}
    for k, (_, col) in keys.items():
        vals = [v[col] for v in snap.values() if v[col] is not None]
        if len(vals) >= 5:
            stats[k] = (sum(vals) / len(vals), statistics.pstdev(vals) or 1.0)
    scores = {}
    for c, s in snap.items():
        z = {}
        for k, (sign, col) in keys.items():
            if k not in stats or s[col] is None:
                continue
            m, sd = stats[k]
            x = (s[col] - m) / sd
            z[k] = sign * max(-3, min(3, x))
        if len(z) < 3:
            continue
        # g is clipped: extreme growth is not better, so winsorise at +1
        if "g" in z:
            z["g"] = min(z["g"], 1.0)
        w = {"pe_pct": 1.0, "tp": 1.2, "g": 0.5, "dy": 0.4, "cov": 0.6, "pe": 0.6}
        scores[c] = sum(w[k] * v for k, v in z.items()) / sum(w[k] for k in z)
    return scores


def simulate(feats, codes, selector, K=6, freq="M"):
    """selector(snapshot) -> list of codes. Equity chained across periods."""
    cal = sorted({d for c in codes for d in feats[c]["dates"] if d >= START})
    reb = month_ends(cal) if freq == "M" else [
        d for d in month_ends(cal) if d[5:7] in ("01", "04", "07", "10")]
    equity = 1.0
    daily = []
    prev_codes = []
    holdings_log = []
    for r_i, d in enumerate(reb):
        snap = panel_at(feats, codes, d)
        picked = selector(snap)[:K]
        entries = {}
        for c in picked:
            f = feats[c]
            j = idx_of(f["dates"], d)
            if j is None or j + 1 >= len(f["dates"]):
                continue
            entries[c] = (j + 1, f["o"][j + 1])
        nxt = reb[r_i + 1] if r_i + 1 < len(reb) else cal[-1]
        turnover = (len(set(entries) - set(prev_codes)) + len(set(prev_codes) - set(entries))) \
            / max(len(entries), 1) if entries else 0.0
        turnover = min(turnover, 2.0)
        equity *= (1 - COST * turnover)
        holdings_log.append({"d": d, "codes": list(entries), "turnover": round(turnover, 3)})
        wt = 1.0 / max(K, 1)
        cash_w = max(1.0 - wt * len(entries), 0.0)
        seg = [x for x in cal if d < x <= nxt]
        last_val = None
        for dt in seg:
            val = cash_w * (1 + CASH) ** (max((_d(dt) - _d(d)).days, 0) / 365.0)
            for c, (j0, p0) in entries.items():
                f = feats[c]
                j = idx_of(f["dates"], dt)
                val += wt * (f["c"][j] / p0 if j is not None and j >= j0 else 1.0)
            last_val = equity * val
            daily.append((dt, last_val))
        if last_val is not None:
            equity = last_val
        prev_codes = list(entries)
    return daily, holdings_log


def _d(s):
    y, m, dd = map(int, s.split("-"))
    import datetime
    return datetime.date(y, m, dd)


def stats(daily, label=""):
    if not daily:
        return None
    m = {}
    for d, v in daily:
        m[d] = v
    ds = sorted(m)
    vs = [m[d] for d in ds]
    rets = [vs[i] / vs[i - 1] - 1 for i in range(1, len(vs))]
    yrs = (_d(ds[-1]) - _d(ds[0])).days / 365.25
    cagr = vs[-1] ** (1 / yrs) - 1 if yrs > 0 and vs[-1] > 0 else float("nan")
    peak, dd = vs[0], 0.0
    for v in vs:
        peak = max(peak, v)
        dd = min(dd, v / peak - 1)
    sd = statistics.pstdev(rets) if len(rets) > 1 else 0
    sharpe = (statistics.mean(rets) / sd * math.sqrt(252)) if sd else 0
    yr_ret = {}
    for y in sorted({d[:4] for d in ds}):
        iny = [d for d in ds if d[:4] == y]
        prev_days = [d for d in ds if d < iny[0]]
        base = m[prev_days[-1]] if prev_days else m[iny[0]]
        yr_ret[y] = m[iny[-1]] / base - 1
    return {"label": label, "cagr": cagr, "maxdd": dd, "calmar": cagr / abs(dd) if dd else 0,
            "sharpe": sharpe, "vol": sd * math.sqrt(252), "years": yrs,
            "final": vs[-1], "annual": yr_ret, "start": ds[0], "end": ds[-1]}


def slice_daily(daily, a, b):
    return [(d, v) for d, v in sorted(daily) if a <= d <= b]


def main():
    feats = se.build()
    print("feats built")
    results = {"strategies": {}, "buyhold": {}, "meta": {}}

    def run_rule(rule, K=6, freq="M"):
        sel = lambda snap, rule=rule, K=K: select(snap, rule, K)  # noqa: E731
        return simulate(feats, fd.CODES, sel, K=K, freq=freq)

    def run_comp(K=6, freq="M"):
        def sel(snap):
            sc = composite_rule(snap)
            return [c for c, _ in sorted(sc.items(), key=lambda x: -x[1])[:K]]
        return simulate(feats, fd.CODES, sel, K=K, freq=freq)

    all_res = []
    for name, rule in RULES.items():
        dl, log = run_rule(rule)
        s_all = stats(dl, name)
        s_tr = stats(slice_daily(dl, START, TRAIN_END), name + " 训练")
        s_oo = stats(slice_daily(dl, OOS_START, "2026-12-31"), name + " 样本外")
        all_res.append((name, s_all, s_tr, s_oo, dl, log))
        print(f"{name:16s} 全 {s_all['cagr']:7.2%} 回撤{s_all['maxdd']:7.2%} "
              f"Calmar {s_all['calmar']:5.2f} | 训练 {s_tr['cagr']:7.2%} "
              f"| 样本外 {s_oo['cagr']:7.2%}")

    for K in (4, 6, 8):
        dl, log = run_comp(K=K)
        s_all = stats(dl, f"E_复合 K={K}")
        s_tr = stats(slice_daily(dl, START, TRAIN_END), "train")
        s_oo = stats(slice_daily(dl, OOS_START, "2026-12-31"), "oos")
        all_res.append((f"E_复合K{K}", s_all, s_tr, s_oo, dl, log))
        print(f"{'E_复合K%d' % K:14s} 全 {s_all['cagr']:7.2%} 回撤{s_all['maxdd']:7.2%} "
              f"Calmar {s_all['calmar']:5.2f} | 训练 {s_tr['cagr']:7.2%} "
              f"| 样本外 {s_oo['cagr']:7.2%} | 波动 {s_all['vol']:.2%}")

    # buy & hold benchmarks
    def bh(c):
        f = feats[c]
        d0 = next(d for d in f["dates"] if d >= START)
        j0 = f["dates"].index(d0)
        base = f["o"][j0]
        return [(d, f["c"][j] / base) for j, d in enumerate(f["dates"]) if d >= d0]

    for c in ("510300", "512890", "515080", "159920", "510500"):
        dl = bh(c)
        s = stats(dl, c)
        results["buyhold"][c] = s
        print(f"买入持有 {fd.NAMES[c]:14s} 全 {s['cagr']:7.2%} 回撤{s['maxdd']:7.2%} "
              f"| 样本外 {stats(slice_daily(dl, OOS_START, '2026-12-31'))['cagr']:7.2%}")

    # equal-weight buy & hold of all 48
    paths = {}
    for c in fd.CODES:
        f = feats[c]
        d0 = next((d for d in f["dates"] if d >= START), None)
        if d0 is None:
            continue
        j0 = f["dates"].index(d0)
        paths[c] = {d: f["c"][j] / f["o"][j0] for j, d in enumerate(f["dates"]) if d >= d0}
    alld = sorted(set().union(*[set(p) for p in paths.values()]))
    lastv = {}
    dl_eq = []
    for d in alld:
        vals = []
        for c, p in paths.items():
            if d in p:
                lastv[c] = p[d]
            if c in lastv:
                vals.append(lastv[c])
        dl_eq.append((d, sum(vals) / len(vals)))
    s = stats(dl_eq, "全池等权")
    results["buyhold"]["EW48"] = s
    print(f"全池等权 48     全 {s['cagr']:7.2%} 回撤{s['maxdd']:7.2%} | 样本外 "
          f"{stats(slice_daily(dl_eq, OOS_START, '2026-12-31'))['cagr']:7.2%}")

    for name, s_all, s_tr, s_oo, dl, log in all_res:
        results["strategies"][name] = {
            "all": s_all, "train": s_tr, "oos": s_oo,
            "curve": [(d, round(v, 4)) for d, v in dl[::5]],
            "holdings": log[-6:]}
    results["meta"] = {"universe": len(fd.CODES), "cost": COST,
                       "cash": CASH, "rebalance": "monthly"}
    with open(os.path.join(OUT, "fund_portfolio.json"), "w", encoding="utf-8") as fp:
        json.dump(results, fp, ensure_ascii=False)

    for name in ("B_低估值+目标价", "E_复合K6"):
        s = results["strategies"].get(name)
        if not s:
            continue
        print(f"\n{name} 年度收益:")
        for y, r in s["all"]["annual"].items():
            print(f"  {y}: {r:+7.2%}")


if __name__ == "__main__":
    main()

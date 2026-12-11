"""Rolling walk-forward with parameter re-selection inside each train window.

Grid (72 per fold):
  RSI 25/28/30/32
  ADX 15/20/25
  K 4/5
  pos20 sell 0.80/0.85/0.90

Train 36 months -> test next 12 months (last test ends 2026-09-30).
Parameters are frozen in the test window. Test daily returns are concatenated
to form one walk-forward equity curve.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import study_final as sf  # noqa: E402

FOLDS = [
    ("2018-01-01", "2020-12-31", "2021-01-01", "2021-12-31"),
    ("2019-01-01", "2021-12-31", "2022-01-01", "2022-12-31"),
    ("2020-01-01", "2022-12-31", "2023-01-01", "2023-12-31"),
    ("2021-01-01", "2023-12-31", "2024-01-01", "2024-12-31"),
    ("2022-01-01", "2024-12-31", "2025-01-01", "2025-12-31"),
    ("2023-01-01", "2025-12-31", "2026-01-01", sf.CUTOFF),
]
RSIS = (25, 28, 30, 32)
ADXS = (15, 20, 25)
KS = (4, 5)
POSS = (0.80, 0.85, 0.90)
DEFAULT = {"rsi": 30, "adx": 20, "K": 4, "pos": 0.85}


def met(m):
    return {k: round(m[k], 4) for k in
            ("cagr", "max_dd", "calmar", "sharpe", "sortino", "exposure",
             "trades", "win_rate", "avg_hold", "final")}


def score(m):
    return 0.70 * m["cagr"] + 0.30 * min(m["calmar"], 2.0) / 2.0


def main():
    prices = sf.fetch_hfq()
    codes = list(sf.IND_CODES)
    sf.CODES = codes
    sf.sb.CODES = codes
    feats = sf.sb.compute_features(prices, {c: [] for c in codes})
    for c in codes:
        sf.add_pro_features(feats[c]["f"], feats[c]["h"], feats[c]["l"])
    sf.register_conditions()

    for r in RSIS:
        for a in ADXS:
            name = f"rsi{r}_adx{a}"
            sf.sb.ALL_BUYS[name] = (
                lambda rr, aa: lambda f: [
                    x and y for x, y in zip(
                        sf.sb._cmp(f["rsi14"], "<", rr),
                        sf.sb._cmp(f["adx"], ">", aa))])(r, a)
    for p in POSS:
        sf.sb.SELLS[f"pos20>{p}"] = (
            lambda pp: lambda f, e: sf.sb._cmp(f["pos20"], ">", pp))(p)

    def run(buy, sell, K, start, end):
        return sf.simulate(feats, buy, sell, K=K, steps_in=2, steps_out=1,
                           add_gap=5, sell_gap=5, add_mode="drop5",
                           max_hold=120, start=start, end=end,
                           codes=codes, rank="dd120", cash_rate=0.02)

    out = {"grid": {"rsi": RSIS, "adx": ADXS, "K": KS, "pos20": POSS},
           "folds": [], "combined": {}, "selected": []}
    all_rets = []
    for (tr_s, tr_e, te_s, te_e) in FOLDS:
        best = None
        for r in RSIS:
            for a in ADXS:
                for K in KS:
                    for p in POSS:
                        m = run(f"rsi{r}_adx{a}", f"pos20>{p}", K, tr_s, tr_e)
                        if (m["trades"] < 20 or m["exposure"] < 0.08
                                or m["max_dd"] < -0.35 or m["cagr"] <= 0):
                            continue
                        s = score(m)
                        if best is None or s > best[0]:
                            best = (s, r, a, K, p, m)
        if best is None:
            best = (None, DEFAULT["rsi"], DEFAULT["adx"], DEFAULT["K"],
                    DEFAULT["pos"], None)
        s, r, a, K, p, trm = best
        tm = run(f"rsi{r}_adx{a}", f"pos20>{p}", K, te_s, te_e)
        if tm["eq"]:
            rets = []
            for i in range(1, len(tm["eq"])):
                rets.append(tm["eq"][i] / tm["eq"][i - 1] - 1)
            all_rets.extend(rets)
        rec = {
            "train": [tr_s, tr_e], "test": [te_s, te_e],
            "selected": {"rsi": r, "adx": a, "K": K, "pos20": p},
            "train_metrics": met(trm) if trm else None,
            "test_metrics": met(tm),
            "train_score": round(s, 4) if s is not None else None,
        }
        out["folds"].append(rec)
        out["selected"].append(rec["selected"])
        print(f"{te_s[:4]} select RSI{r} ADX{a} K{K} pos{p} | "
              f"test {tm['cagr']*100:.2f}% / {tm['max_dd']*100:.1f}% "
              f"| train {trm['cagr']*100 if trm else 0:.2f}%")

    eq = [1.0]
    for x in all_rets:
        eq.append(eq[-1] * (1 + x))
    years = len(all_rets) / 244.0
    cagr = eq[-1] ** (1 / years) - 1 if years > 0 else None
    peak = eq[0]
    dd = 0.0
    for v in eq:
        peak = max(peak, v)
        dd = min(dd, v / peak - 1)
    out["combined"] = {
        "days": len(all_rets), "years": round(years, 3),
        "cagr": round(cagr, 4) if cagr is not None else None,
        "max_dd": round(dd, 4),
        "final": round(eq[-1], 4),
        "positive_folds": sum(1 for f in out["folds"]
                              if f["test_metrics"]["cagr"] > 0),
        "folds": len(out["folds"]),
    }
    # default-param test for comparison (no re-selection)
    dflt_rets = []
    for (_, _, te_s, te_e) in FOLDS:
        m = run("rsi30_adx20", "pos20>0.85", 4, te_s, te_e)
        for i in range(1, len(m["eq"])):
            dflt_rets.append(m["eq"][i] / m["eq"][i - 1] - 1)
    deq = [1.0]
    for x in dflt_rets:
        deq.append(deq[-1] * (1 + x))
    dy = len(dflt_rets) / 244.0
    out["default_frozen"] = {
        "cagr": round(deq[-1] ** (1 / dy) - 1, 4) if dy else None,
        "max_dd": round(min(0, min(
            (v / max(deq[:i + 1]) - 1) for i, v in enumerate(deq))), 4),
        "final": round(deq[-1], 4),
    }
    print("combined", out["combined"])
    print("default", out["default_frozen"])

    with open(os.path.join(sf.OUT, "walkforward_results.json"), "w",
              encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, default=str)
    print("saved walkforward_results.json")


if __name__ == "__main__":
    main()

"""Refinement around the walk-forward winner:
RSI(14)<30 entry, pos20>0.85 exit, K slots, 2 tranches in, 1 tranche out.

One-at-a-time sensitivity + local grid + per-benchmark attribution.
All PIT, 10 bps/side, idle cash 2%.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import study_final as sf  # noqa: E402

OUT = sf.OUT


def brief(label, m):
    return (f"{label:52s} CAGR={m['cagr']*100:6.2f}% DD={m['max_dd']*100:7.2f}% "
            f"Calmar={m['calmar']:5.2f} Sharpe={m['sharpe']:5.2f} "
            f"expo={m['exposure']*100:5.1f}% n={m['trades']:3d} "
            f"win={m['win_rate']*100:5.1f}% hold={m['avg_hold']:5.1f}")


def metrics(m):
    return {k: m[k] for k in ("cagr", "max_dd", "calmar", "sharpe", "sortino",
                              "exposure", "trades", "win_rate", "avg_hold",
                              "final")}


def run(feats, **kw):
    args = dict(buy="rsi<30", sell="pos20>0.85", K=5, steps_in=2, steps_out=1,
                add_gap=5, sell_gap=5, add_mode="drop5", max_hold=120,
                stop_loss=None, start=sf.START, end=sf.CUTOFF)
    args.update(kw)
    buy, sell = args.pop("buy"), args.pop("sell")
    full = sf.simulate(feats, buy, sell, **args)
    tr = sf.simulate(feats, buy, sell, **{**args, "end": sf.TRAIN_END})
    oo = sf.simulate(feats, buy, sell, **{**args, "start": sf.OOS_START})
    return full, tr, oo


def main():
    prices = sf.fetch_hfq()
    pit = sf.load_pit()
    feats = sf.sb.compute_features(prices, pit)
    for c in sf.CODES:
        sf.add_pro_features(feats[c]["f"], feats[c]["h"], feats[c]["l"])
    sf.register_conditions()
    res = {"base": None, "buy": [], "sell": [], "hold": [], "stop": [],
           "slots": [], "rank": [], "grid": [], "bench": [], "notes": {}}

    base_full, base_tr, base_oo = run(feats)
    print("BASE", brief("rsi<30 pos20 K5 in2 out1 drop5 h120", base_full))
    print("  TRAIN", brief("", base_tr))
    print("  OOS  ", brief("", base_oo))
    res["base"] = {"full": metrics(base_full), "train": metrics(base_tr),
                   "oos": metrics(base_oo)}

    print("\n== buy condition ==")
    for b in ("rsi<25", "rsi<28", "rsi<30", "rsi<32", "rsi<35", "dd60<-12%",
              "dd60<-15%", "dd120<-20%", "kdj_low_golden", "kdj_k<20",
              "macd_golden", "pe_pct250<30%", "dy_pct250>80%", "value_growth"):
        f, t, o = run(feats, buy=b)
        res["buy"].append({"name": b, "full": metrics(f), "train": metrics(t),
                           "oos": metrics(o)})
        print(" ", brief(b, f), "| OOS", f"{o['cagr']*100:.2f}%/{o['max_dd']*100:.1f}%")

    print("\n== sell condition (out=1) ==")
    for s in ("pos20>0.80", "pos20>0.85", "pos20>0.90", "kdj_j>100",
              "kdj_j>80", "macd_dead", "ma20<ma60", "rsi>65", "rsi>70"):
        f, t, o = run(feats, sell=s)
        res["sell"].append({"name": s, "full": metrics(f), "train": metrics(t),
                            "oos": metrics(o)})
        print(" ", brief(s, f), "| OOS", f"{o['cagr']*100:.2f}%/{o['max_dd']*100:.1f}%")

    print("\n== max hold ==")
    for h in (20, 30, 45, 60, 90, 120, 180, 250, 10000):
        f, t, o = run(feats, max_hold=h)
        res["hold"].append({"h": h, "full": metrics(f), "train": metrics(t),
                            "oos": metrics(o)})
        print(" ", brief(f"max_hold={h}", f), "| OOS", f"{o['cagr']*100:.2f}%/{o['max_dd']*100:.1f}%")

    print("\n== stop loss ==")
    for sl in (None, -0.05, -0.08, -0.10, -0.12, -0.15, -0.20, -0.25):
        f, t, o = run(feats, stop_loss=sl)
        res["stop"].append({"sl": sl, "full": metrics(f), "train": metrics(t),
                            "oos": metrics(o)})
        print(" ", brief(f"stop={sl}", f), "| OOS", f"{o['cagr']*100:.2f}%/{o['max_dd']*100:.1f}%")

    print("\n== slots K ==")
    for k in (2, 3, 4, 5, 6, 8, 10):
        f, t, o = run(feats, K=k)
        res["slots"].append({"K": k, "full": metrics(f), "train": metrics(t),
                             "oos": metrics(o)})
        print(" ", brief(f"K={k}", f), "| OOS", f"{o['cagr']*100:.2f}%/{o['max_dd']*100:.1f}%")

    print("\n== candidate ranking ==")
    for r in ("dd120", "pe", "dy", "mom"):
        f, t, o = run(feats, rank=r)
        res["rank"].append({"rank": r, "full": metrics(f), "train": metrics(t),
                            "oos": metrics(o)})
        print(" ", brief(f"rank={r}", f), "| OOS", f"{o['cagr']*100:.2f}%/{o['max_dd']*100:.1f}%")

    print("\n== local grid: K x hold x stop ==")
    grid = []
    for k in (4, 5, 6):
        for h in (60, 90, 120, 180):
            for sl in (None, -0.12, -0.15):
                f, t, o = run(feats, K=k, max_hold=h, stop_loss=sl)
                grid.append({"K": k, "h": h, "sl": sl, "full": metrics(f),
                             "train": metrics(t), "oos": metrics(o)})
    def score(r):
        t = r["train"]
        return 0.7 * t["cagr"] + 0.3 * min(t["calmar"], 2.0) / 2.0
    grid.sort(key=score, reverse=True)
    res["grid"] = grid
    for r in grid[:12]:
        print(f"  K={r['K']} h={r['h']} sl={r['sl']} | TR "
              f"{r['train']['cagr']*100:.2f}%/{r['train']['max_dd']*100:.1f}% "
              f"| OOS {r['oos']['cagr']*100:.2f}%/{r['oos']['max_dd']*100:.1f}% "
              f"| FULL {r['full']['cagr']*100:.2f}%/{r['full']['max_dd']*100:.1f}%")

    # chosen: pick best train with exposure>=0.20, trades>=25, DD>=-0.30
    ok = [r for r in grid if r["train"]["exposure"] >= 0.20 and
          r["train"]["trades"] >= 25 and r["train"]["max_dd"] >= -0.30]
    pick = max(ok, key=score) if ok else grid[0]
    res["pick"] = pick
    print("\nPICK", brief(f"K={pick['K']} h={pick['h']} sl={pick['sl']}", pick["full"]))
    print("  TR", brief("", pick["train"]))
    print("  OOS", brief("", pick["oos"]))

    print("\n== per benchmark: pick rule vs buy&hold ==")
    for c in sf.BENCH_CODES:
        f, t, o = run(feats, codes=[c], K=1, steps_in=pick.get("in", 2),
                      max_hold=pick["h"], stop_loss=pick["sl"])
        bh = sf.buyhold_one(feats, c)
        res["bench"].append({"code": c, "name": sf.NAMES[c],
                             "strategy": metrics(f), "train": metrics(t),
                             "oos": metrics(o),
                             "buyhold": {k: bh[k] for k in
                                         ("cagr", "max_dd", "calmar", "sharpe")}})
        print(f"  {c} {sf.NAMES[c]:22s} strat {f['cagr']*100:6.2f}%/"
              f"{f['max_dd']*100:6.1f}% vs BH {bh['cagr']*100:6.2f}%/"
              f"{bh['max_dd']*100:6.1f}%")

    with open(os.path.join(OUT, "refine_results.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1, default=str)
    print("\nsaved refine_results.json")


if __name__ == "__main__":
    main()

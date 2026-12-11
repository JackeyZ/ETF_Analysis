"""MACD / KDJ conditions in the same no-look-ahead, staged-position framework."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import study_backtest as sb  # noqa: E402
import study_scale as ss  # noqa: E402

NEW_BUYS = ["macd_golden", "macd_hist>0", "kdj_j<20", "kdj_j<0", "kdj_k<20",
            "kdj_kd_golden", "kdj_low_golden", "kdj_j20_macd_up"]
NEW_SELLS = ["macd_dead", "macd_hist<0", "kdj_j>80", "kdj_j>100",
             "kdj_kd_dead", "pos20>0.85", "time_only"]
OLD_BEST = [("dd60<-12%", "pos20>0.85")]


def mbrief(m):
    return (f"n={m['trades']:4d} win={m['win_rate']*100:5.1f}% "
            f"CAGR={m['cagr']*100:6.2f}% DD={m['max_dd']*100:6.1f}% "
            f"expo={m.get('exposure',0)*100:5.1f}%")


def main():
    prices = sb.fetch_prices()
    pit = sb.load_pit()
    feats = sb.compute_features(prices, pit)

    # sanity check the new arrays are causal-shaped and non-degenerate
    for c in sb.CODES[:3]:
        f = feats[c]["f"]
        print(c, "kdj_j valid", sum(1 for x in f["kdj_j"] if x is not None),
              "macd_golden signals", sum(sb._cross(f["macd"], f["macd_signal"], True)))

    stage1 = []
    print("\n== stage 1: full-position MACD/KDJ combos ==")
    for b in NEW_BUYS:
        for s in NEW_SELLS:
            for hold in (60, 120):
                tr = sb.run_backtest(feats, [b], [s], hold, None, None,
                                     "2018-01-01", sb.TRAIN_END)
                if tr["trades"] < 30 or tr["win_rate"] < 0.50 or tr["max_dd"] < -0.35:
                    continue
                oo = sb.run_backtest(feats, [b], [s], hold, None, None,
                                     sb.OOS_START, sb.CUTOFF)
                if oo["trades"] < 10:
                    continue
                stage1.append({"buy": b, "sell": s, "hold": hold,
                               "train": {k: v for k, v in tr.items() if k != "trades_detail"},
                               "oos": {k: v for k, v in oo.items() if k != "trades_detail"},
                               "score": 0.55 * tr["cagr"] + 0.35 * oo["cagr"] +
                                        0.05 * tr["win_rate"] + 0.05 * oo["win_rate"]})
    stage1.sort(key=lambda x: x["score"], reverse=True)
    for r in stage1[:20]:
        print(f"  {r['buy']:18s} {r['sell']:14s} h={r['hold']:3d} score={r['score']:.4f} "
              f"| TR {mbrief(r['train'])} | OOS {mbrief(r['oos'])}")

    top_buys = list(dict.fromkeys(r["buy"] for r in stage1[:12]))
    top_sells = list(dict.fromkeys(r["sell"] for r in stage1[:12]))
    print("\ntop buys:", top_buys)
    print("top sells:", top_sells)

    stage2 = []
    print("\n== stage 2: staged entry/exit on MACD/KDJ ==")
    for b in top_buys:
        for s in top_sells:
            for si in (1, 2, 3):
                for so in (1, 2, 3):
                    tr = ss.run_all(feats, b, s, si, so, 5, 5, "persist", 120,
                                    "2018-01-01", sb.TRAIN_END)
                    if tr["trades"] < 25 or tr["win_rate"] < 0.55 or tr["max_dd"] < -0.35:
                        continue
                    oo = ss.run_all(feats, b, s, si, so, 5, 5, "persist", 120,
                                    sb.OOS_START, sb.CUTOFF)
                    fu = ss.run_all(feats, b, s, si, so, 5, 5, "persist", 120,
                                    "2018-01-01", sb.CUTOFF)
                    stage2.append({"buy": b, "sell": s, "steps_in": si, "steps_out": so,
                                   "max_hold": 120, "train": tr, "oos": oo, "full": fu,
                                   "score": 0.45 * tr["cagr"] + 0.35 * oo["cagr"] +
                                            0.10 * tr["win_rate"] + 0.10 * fu["win_rate"]})
    stage2.sort(key=lambda x: x["score"], reverse=True)
    for r in stage2[:20]:
        print(f"  {r['buy']:18s} {r['sell']:14s} in={r['steps_in']} out={r['steps_out']} "
              f"score={r['score']:.4f} | TR {mbrief(r['train'])} | "
              f"OOS {mbrief(r['oos'])} | FULL {mbrief(r['full'])}")

    best_by_cagr = sorted(stage2, key=lambda x: x["full"]["cagr"], reverse=True)[:10]
    print("\n== top by full CAGR ==")
    for r in best_by_cagr:
        print(f"  {r['buy']:18s} {r['sell']:14s} in={r['steps_in']} out={r['steps_out']} "
              f"| FULL {mbrief(r['full'])}")

    with open(os.path.join(sb.OUT, "indicator_results.json"), "w", encoding="utf-8") as f:
        json.dump({"stage1": stage1, "stage2": stage2,
                   "best_by_full_cagr": best_by_cagr}, f, ensure_ascii=False, indent=1)
    print("\nsaved indicator_results.json")


if __name__ == "__main__":
    main()

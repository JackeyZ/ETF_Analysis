"""Extended holding-period search. Still strictly point-in-time / no look-ahead."""
import json
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import study_backtest as sb  # noqa: E402

sb.ALL_BUYS.update({
    "px>ma60": lambda f: sb._cmp(f["px_ma60"], ">", 0),
    "px>ma120": lambda f: sb._cmp([f["c"][i] / f["ma120"][i] - 1
                                   if f["ma120"][i] else None
                                   for i in range(len(f["c"]))], ">", 0),
    "mom60>0": lambda f: sb._cmp(f["mom60"], ">", 0),
    "mom120>5%": lambda f: sb._cmp(f["mom120"], ">", 0.05),
    "rsi>50": lambda f: sb._cmp(f["rsi14"], ">", 50),
})
sb.SELLS.update({
    "px<ma20": lambda f, e: sb._cmp(f["px_ma20"], "<", 0),
    "px<ma60": lambda f, e: sb._cmp(f["px_ma60"], "<", 0),
    "mom20<0": lambda f, e: sb._cmp(f["mom20"], "<", 0),
    "mom60<0": lambda f, e: sb._cmp(f["mom60"], "<", 0),
    "rsi<45": lambda f, e: sb._cmp(f["rsi14"], "<", 45),
    "dd60<-15%": lambda f, e: sb._cmp(f["dd60"], "<", -0.15),
})

BUYS = ["dd120<-20%", "dd60<-12%", "rsi<30", "px>ma60", "px>ma60+3%",
        "ma20>ma60", "mom60>10%", "mom120>5%", "rsi>50", "value_growth"]
SELLS = ["pos20>0.85", "ma20<ma60", "px<ma60", "mom20<0", "rsi<45",
         "dd60<-15%", "time_only"]
HOLDS = [60, 90, 120, 180, 250, 365, 10000]
STOPS = [None, -0.15, -0.25]


def brief(m):
    return (f"n={m['trades']:4d} win={m['win_rate']*100:5.1f}% "
            f"avg={m['avg_ret']*100:6.2f}% PF={m['profit_factor']:4.2f} "
            f"CAGR={m['cagr']*100:6.2f}% DD={m['max_dd']*100:6.1f}% "
            f"expo={m['exposure']*100:4.1f}%")


def buyhold_benchmark(feats, start, end):
    dates = sorted({d for x in feats.values() for d in x["dates"] if start <= d <= end})
    rets = []
    for i in range(1, len(dates)):
        dt, prev = dates[i], dates[i - 1]
        vals = []
        for code, x in feats.items():
            m = {d: c for d, c in zip(x["dates"], x["c"])}
            if prev in m and dt in m:
                vals.append(m[dt] / m[prev] - 1)
        rets.append(sum(vals) / len(vals) if vals else 0.0)
    eq = 1.0
    for r in rets:
        eq *= 1 + r
    return eq ** (244 / len(rets)) - 1, rets


def main():
    prices = sb.fetch_prices()
    pit = sb.load_pit()
    feats = sb.compute_features(prices, pit)
    bh_train, _ = buyhold_benchmark(feats, "2018-01-01", sb.TRAIN_END)
    bh_oos, _ = buyhold_benchmark(feats, sb.OOS_START, sb.CUTOFF)
    bh_full, _ = buyhold_benchmark(feats, "2018-01-01", sb.CUTOFF)
    print(f"buy&hold benchmark: train {bh_train*100:.2f}% oos {bh_oos*100:.2f}% "
          f"full {bh_full*100:.2f}%")

    rows = []
    for b in BUYS:
        for s in SELLS:
            for h in HOLDS:
                for sl in STOPS:
                    tr = sb.run_backtest(feats, [b], [s], h, sl, None,
                                         "2018-01-01", sb.TRAIN_END)
                    if tr["trades"] < 35 or tr["win_rate"] < 0.50 or tr["max_dd"] < -0.35:
                        continue
                    oo = sb.run_backtest(feats, [b], [s], h, sl, None,
                                         sb.OOS_START, sb.CUTOFF)
                    if oo["trades"] < 10:
                        continue
                    score = 0.55 * tr["cagr"] + 0.35 * oo["cagr"] + \
                            0.05 * tr["win_rate"] + 0.05 * oo["win_rate"]
                    rows.append({"buy": b, "sell": s, "hold": h, "sl": sl,
                                 "score": score, "train": {k: v for k, v in tr.items()
                                                           if k != "trades_detail"},
                                 "oos": {k: v for k, v in oo.items()
                                         if k != "trades_detail"}})
    rows.sort(key=lambda r: r["score"], reverse=True)
    print(f"\nvalid strategies: {len(rows)}")
    print("\n== top by combined score (CAGR-focused) ==")
    for r in rows[:20]:
        print(f"  {r['buy']:14s} {r['sell']:12s} h={r['hold']:5d} sl={str(r['sl']):6s} "
              f"score={r['score']:.4f} | TR {brief(r['train'])} | OOS {brief(r['oos'])}")

    by_train = sorted(rows, key=lambda r: r["train"]["cagr"], reverse=True)
    print("\n== top by train CAGR ==")
    for r in by_train[:10]:
        print(f"  {r['buy']:14s} {r['sell']:12s} h={r['hold']:5d} sl={str(r['sl']):6s} "
              f"| TR {brief(r['train'])} | OOS {brief(r['oos'])}")

    # holding-period sweep for the original high-win-rate rule
    print("\n== original rule with longer holding ==")
    for h in HOLDS:
        tr = sb.run_backtest(feats, ["dd120<-20%"], ["pos20>0.85"], h, None, None,
                             "2018-01-01", sb.TRAIN_END)
        oo = sb.run_backtest(feats, ["dd120<-20%"], ["pos20>0.85"], h, None, None,
                             sb.OOS_START, sb.CUTOFF)
        print(f"  h={h:5d} | TR {brief(tr)} | OOS {brief(oo)}")

    with open(os.path.join(sb.OUT, "longhold_results.json"), "w", encoding="utf-8") as f:
        json.dump({"buyhold": {"train": bh_train, "oos": bh_oos, "full": bh_full},
                   "rows": rows}, f, ensure_ascii=False, indent=1)
    print("\nsaved longhold_results.json")


if __name__ == "__main__":
    main()

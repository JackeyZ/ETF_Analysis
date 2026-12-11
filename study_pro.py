"""Round 2: textbook / professional timing indicators on the same PIT data.

Implemented with standard published parameters:
  * SuperTrend(10, 3)                       Olivier Seban
  * ADX(14) + DI direction, ADX>20          Wilder 1978 / common regime filter
  * Donchian Turtle S1 20/10, S2 55/20      Curtis Faith
  * Bollinger %B(20,2) lower-band + 200SMA  John Bollinger / Connors filter
  * RSI(2)<10 + close>200SMA, exit 5SMA     Connors & Alvarez
  * MA250 regime, MACD DIF>0 regime         classic trend filters
All: close signal -> next open, 10 bps/side, idle cash 2%, max K=5 names.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import study_final as sf  # noqa: E402


def add_extra(f, hi, lo):
    n = len(f["c"])
    dh55, dl20 = [], []
    for i in range(n):
        dh55.append(max(hi[max(0, i - 55):i]) if i >= 55 else None)
        dl20.append(min(lo[max(0, i - 20):i]) if i >= 20 else None)
    f["don_hi55"], f["don_lo20"] = dh55, dl20
    f["ma5"] = [sum(f["c"][max(0, i - 4):i + 1]) / min(i + 1, 5) for i in range(n)]
    f["ma250"] = [sum(f["c"][max(0, i - 249):i + 1]) / min(i + 1, 250)
                  for i in range(n)]
    f["px_ma250"] = [f["c"][i] / f["ma250"][i] - 1
                     if i >= 249 and f["ma250"][i] else None for i in range(n)]
    f["px_ma5"] = [f["c"][i] / f["ma5"][i] - 1 if f["ma5"][i] else None
                   for i in range(n)]


def _gt(a, b):
    return [x is not None and y is not None and x > y for x, y in zip(a, b)]


def _lt(a, b):
    return [x is not None and y is not None and x < y for x, y in zip(a, b)]


def register():
    B, S = sf.sb.ALL_BUYS, sf.sb.SELLS
    B.update({
        "adx20_di_up": lambda f: [a and b and c for a, b, c in
                                  zip(sf.sb._cmp(f["adx"], ">", 20),
                                      _gt(f["di_plus"], f["di_minus"]),
                                      sf.sb._cmp(f["px_ma200"], ">", 0))],
        "adx20_di_up_nofilter": lambda f: [a and b for a, b in
                                           zip(sf.sb._cmp(f["adx"], ">", 20),
                                               _gt(f["di_plus"], f["di_minus"]))],
        "turtle20": lambda f: [f["don_hi20"][i] is not None and
                               f["c"][i] > f["don_hi20"][i]
                               for i in range(len(f["c"]))],
        "turtle55": lambda f: [f["don_hi55"][i] is not None and
                               f["c"][i] > f["don_hi55"][i]
                               for i in range(len(f["c"]))],
        "boll_lower_uptrend": lambda f: [a and b for a, b in
                                         zip(sf.sb._cmp(f["boll_pctb"], "<", 0.0),
                                             sf.sb._cmp(f["px_ma200"], ">", 0))],
        "rsi_adx20": lambda f: [a and b for a, b in
                                zip(sf.sb._cmp(f["rsi14"], "<", 30),
                                    sf.sb._cmp(f["adx"], ">", 20))],
        "rsi2_uptrend": lambda f: [a and b for a, b in
                                   zip(sf.sb._cmp(f["rsi2"], "<", 10),
                                       sf.sb._cmp(f["px_ma200"], ">", 0))],
        "ma250_up": lambda f: sf.sb._cmp(f["px_ma250"], ">", 0),
        "macd_zero_up": lambda f: sf.sb._cmp(f["macd"], ">", 0),
        "supertrend_up": lambda f: [a == 1 and b == -1 for a, b in
                                    zip(f["st_trend"], [None] + f["st_trend"][:-1])],
    })
    S.update({
        "adx_di_down": lambda f, e: [a or b for a, b in
                                     zip(_lt(f["di_plus"], f["di_minus"]),
                                         sf.sb._cmp(f["adx"], "<", 20))],
        "turtle10": lambda f, e: [f["don_lo10"][i] is not None and
                                  f["c"][i] < f["don_lo10"][i]
                                  for i in range(len(f["c"]))],
        "turtle20_exit": lambda f, e: [f["don_lo20"][i] is not None and
                                       f["c"][i] < f["don_lo20"][i]
                                       for i in range(len(f["c"]))],
        "boll_mid": lambda f, e: sf.sb._cmp(f["boll_pctb"], ">", 0.5),
        "rsi2_exit": lambda f, e: [a or b for a, b in
                                   zip(sf.sb._cmp(f["rsi2"], ">", 70),
                                       sf.sb._cmp(f["px_ma5"], ">", 0))],
        "ma250_down": lambda f, e: sf.sb._cmp(f["px_ma250"], "<", 0),
        "macd_zero_down": lambda f, e: sf.sb._cmp(f["macd"], "<", 0),
        "supertrend_down": lambda f, e: [a == -1 and b == 1 for a, b in
                                         zip(f["st_trend"], [None] + f["st_trend"][:-1])],
    })


STRATS = [
    ("SuperTrend(10,3)", "supertrend_up", "supertrend_down", 4, 250),
    ("ADX>20 & +DI>-DI", "adx20_di_up", "adx_di_down", 4, 250),
    ("ADX>20 & +DI>-DI (no MA200)", "adx20_di_up_nofilter", "adx_di_down", 4, 250),
    ("Turtle S1 20/10", "turtle20", "turtle10", 4, 250),
    ("Turtle S2 55/20", "turtle55", "turtle20_exit", 4, 250),
    ("Boll %B<0 + 200SMA", "boll_lower_uptrend", "boll_mid", 4, 20),
    ("RSI(2)<10 + 200SMA", "rsi2_uptrend", "rsi2_exit", 4, 10),
    ("MA250 regime", "ma250_up", "ma250_down", 4, 250),
    ("MACD DIF>0", "macd_zero_up", "macd_zero_down", 4, 250),
    ("Self RSI<30 / pos20", "rsi<30", "pos20>0.85", 4, 120),
    ("Hybrid RSI<30 & ADX>20", "rsi_adx20", "pos20>0.85", 4, 120),
]


def metrics(m):
    return {k: m[k] for k in ("cagr", "max_dd", "calmar", "sharpe", "sortino",
                              "exposure", "trades", "win_rate", "avg_hold",
                              "final")}


def main():
    prices = sf.fetch_hfq()
    pit = sf.load_pit()
    feats = sf.sb.compute_features(prices, pit)
    for c in sf.CODES:
        sf.add_pro_features(feats[c]["f"], feats[c]["h"], feats[c]["l"])
        add_extra(feats[c]["f"], feats[c]["h"], feats[c]["l"])
    sf.register_conditions()
    register()

    bh = sf.basket_buyhold2(feats, sf.IND_CODES)
    print(f"benchmark industry equal-weight buy&hold: CAGR={bh['cagr']*100:.2f}% "
          f"DD={bh['max_dd']*100:.2f}% Calmar={bh['calmar']:.2f} "
          f"Sharpe={bh['sharpe']:.2f}")
    res = {"benchmark": {k: bh[k] for k in ("cagr", "max_dd", "calmar", "sharpe",
                                           "sortino", "exposure")},
           "strategies": []}

    for name, b, s, K, hold in STRATS:
        print(f"\n== {name} ==")
        row = {"name": name, "buy": b, "sell": s, "K": K, "max_hold": hold}
        for label, start, end in (("full", sf.START, sf.CUTOFF),
                                  ("train", sf.START, sf.TRAIN_END),
                                  ("oos", sf.OOS_START, sf.CUTOFF)):
            m = sf.simulate(feats, b, s, K=K, steps_in=2, steps_out=1, add_mode="drop5",
                            max_hold=hold, start=start, end=end)
            row[label] = metrics(m)
            print(f"  {label:5s} CAGR={m['cagr']*100:6.2f}% "
                  f"DD={m['max_dd']*100:7.2f}% Calmar={m['calmar']:5.2f} "
                  f"Sharpe={m['sharpe']:5.2f} expo={m['exposure']*100:5.1f}% "
                  f"n={m['trades']:3d} win={m['win_rate']*100:4.0f}% "
                  f"hold={m['avg_hold']:5.1f}")
        res["strategies"].append(row)

    # one-at-a-time variant tests for the strongest pro family
    print("\n== ADX threshold sensitivity ==")
    res["adx_sens"] = []
    for th in (15, 18, 20, 22, 25, 30):
        B = sf.sb.ALL_BUYS
        B[f"adx{th}_di_up"] = (lambda t: lambda f: [
            a and b and c for a, b, c in
            zip(sf.sb._cmp(f["adx"], ">", t),
                _gt(f["di_plus"], f["di_minus"]),
                sf.sb._cmp(f["px_ma200"], ">", 0))])(th)
        m = sf.simulate(feats, f"adx{th}_di_up", "adx_di_down", K=4,
                        steps_in=2, steps_out=1, add_mode="drop5", max_hold=250)
        oo = sf.simulate(feats, f"adx{th}_di_up", "adx_di_down", K=4,
                         steps_in=2, steps_out=1, add_mode="drop5", max_hold=250,
                         start=sf.OOS_START)
        res["adx_sens"].append({"threshold": th, "full": metrics(m),
                                "oos": metrics(oo)})
        print(f"  ADX>{th}: FULL {m['cagr']*100:5.2f}%/{m['max_dd']*100:6.1f}% "
              f"Calmar={m['calmar']:.2f} | OOS {oo['cagr']*100:5.2f}%/"
              f"{oo['max_dd']*100:6.1f}%")

    with open(os.path.join(sf.OUT, "pro_results.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1, default=str)
    print("\nsaved pro_results.json")


if __name__ == "__main__":
    main()

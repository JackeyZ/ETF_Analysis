"""Systematic multi-indicator fusion.

Methods
  AND   : all factors must agree (2/3/4-factor)
  VOTE  : at least k of n factors agree
  OR    : regime AND (trigger OR trigger ...)
  EXIT  : entry fixed, several exit rules OR-ed

All factors are causal. Portfolio: K=4, 2 tranches (drop5), 1-tranche exit,
120-day cap, 10 bps/side, idle cash 2%. Train 2018-2024, OOS 2025-2026.
"""
import itertools
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import study_final as sf  # noqa: E402

BASE_BUY = {
    "rsi30": "rsi<30",
    "adx20": "adx>20",
    "ma200": "px>ma200",
    "dd60": "dd60<-12%",
    "macdh": "macd_hist>0",
    "kdj20": "kdj_j<20",
    "vol": "vol_ratio>1.2",
    "pe40": "pe_pct250<40%",
}
FUND = {"g0": "g_ttm>0", "peg15": "peg<1.5", "dy60": "dy_pct250>60%"}


def register_base():
    B, S = sf.sb.ALL_BUYS, sf.sb.SELLS
    B.update({
        "adx>20": lambda f: sf.sb._cmp(f["adx"], ">", 20),
        "px>ma200": lambda f: sf.sb._cmp(f["px_ma200"], ">", 0),
        "vol_ratio>1.2": lambda f: sf.sb._cmp(f["vol_ratio"], ">", 1.2),
        "pe_pct250<40%": lambda f: sf.sb._cmp(f["pe_pct250"], "<", 0.40),
        "g_ttm>0": lambda f: sf.sb._cmp(f["g_ttm"], ">", 0),
        "peg<1.5": lambda f: sf.sb._cmp(f["peg"], "<", 1.5),
        "dy_pct250>60%": lambda f: sf.sb._cmp(f["dy_pct250"], ">", 0.60),
    })
    S.update({
        "pos20>0.85": lambda f, e: sf.sb._cmp(f["pos20"], ">", 0.85),
        "kdj_j>100": lambda f, e: sf.sb._cmp(f["kdj_j"], ">", 100),
        "macd_dead": lambda f, e: sf.sb._cross(f["macd"], f["macd_signal"], False),
        "ma20<ma60": lambda f, e: sf.sb._cmp(f["ma20_ma60"], "<", 0),
        "px<ma200": lambda f, e: sf.sb._cmp(f["px_ma200"], "<", 0),
        "rsi>70": lambda f, e: sf.sb._cmp(f["rsi14"], ">", 70),
    })


def combo_fn(names, mode, k=0):
    def fn(f):
        ms = [sf.sb.ALL_BUYS[n](f) for n in names]
        n = len(f["c"])
        if mode == "AND":
            return [all(m[i] for m in ms) for i in range(n)]
        if mode == "OR":
            return [any(m[i] for m in ms) for i in range(n)]
        return [sum(1 for m in ms if m[i]) >= k for i in range(n)]
    return fn


def combo_sell_fn(names):
    def fn(f, e):
        ms = [sf.sb.SELLS[n](f, e) for n in names]
        return [any(m[i] for m in ms) for i in range(len(f["c"]))]
    return fn


def run(feats, buy, sell, **kw):
    base = dict(K=4, steps_in=2, steps_out=1, add_gap=5, sell_gap=5,
                add_mode="drop5", max_hold=120, start=sf.START)
    base.update(kw)
    tr = sf.simulate(feats, buy, sell, **{**base, "end": sf.TRAIN_END})
    if (tr["trades"] < 20 or tr["exposure"] < 0.08 or tr["max_dd"] < -0.35
            or tr["cagr"] <= 0):
        return None
    oo = sf.simulate(feats, buy, sell, **{**base, "start": sf.OOS_START,
                                         "end": sf.CUTOFF})
    fu = sf.simulate(feats, buy, sell, **{**base, "end": sf.CUTOFF})
    return {"buy": buy, "sell": sell, "train": tr, "oos": oo, "full": fu}


def met(m):
    return {k: round(m[k], 4) for k in
            ("cagr", "max_dd", "calmar", "sharpe", "sortino", "exposure",
             "trades", "win_rate", "avg_hold", "final")}


def score(m):
    return 0.70 * m["cagr"] + 0.30 * min(m["calmar"], 2.0) / 2.0


def main():
    t0 = time.time()
    prices = sf.fetch_hfq()
    pit = sf.load_pit()
    feats = sf.sb.compute_features(prices, pit)
    for c in sf.CODES:
        sf.add_pro_features(feats[c]["f"], feats[c]["h"], feats[c]["l"])
    sf.register_conditions()
    register_base()

    results = {"single": [], "and2": [], "and3": [], "and4": [],
               "vote": [], "structured": [], "exit": [], "fund": []}

    def add(bucket, label, buy, sell="pos20>0.85"):
        r = run(feats, buy, sell)
        if not r:
            return None
        rec = {"label": label, "buy": buy, "sell": sell,
               "train_m": met(r["train"]), "oos_m": met(r["oos"]),
               "full_m": met(r["full"])}
        results[bucket].append(rec)
        return rec

    print("== singles ==")
    for label, name in BASE_BUY.items():
        r = add("single", label, name)
        if r:
            print(f"  {label:7s} TR {r['train_m']['cagr']*100:6.2f}%/"
                  f"{r['train_m']['max_dd']*100:6.1f}% OOS "
                  f"{r['oos_m']['cagr']*100:6.2f}%/{r['oos_m']['max_dd']*100:6.1f}%")

    names = list(BASE_BUY)
    print("\n== 2-factor AND ==")
    for a, b in itertools.combinations(names, 2):
        label = f"{a}+{b}"
        reg = f"AND({BASE_BUY[a]}&{BASE_BUY[b]})"
        sf.sb.ALL_BUYS[reg] = combo_fn([BASE_BUY[a], BASE_BUY[b]], "AND")
        r = add("and2", label, reg)
        if r:
            print(f"  {label:14s} TR {r['train_m']['cagr']*100:6.2f}%/"
                  f"{r['train_m']['max_dd']*100:6.1f}% OOS "
                  f"{r['oos_m']['cagr']*100:6.2f}%/{r['oos_m']['max_dd']*100:6.1f}%")

    print("\n== 3-factor AND ==")
    for combo in itertools.combinations(names, 3):
        label = "+".join(combo)
        reg = "AND(" + "&".join(BASE_BUY[x] for x in combo) + ")"
        sf.sb.ALL_BUYS[reg] = combo_fn([BASE_BUY[x] for x in combo], "AND")
        add("and3", label, reg)

    print("\n== 4-factor AND ==")
    for combo in itertools.combinations(names, 4):
        label = "+".join(combo)
        reg = "AND(" + "&".join(BASE_BUY[x] for x in combo) + ")"
        sf.sb.ALL_BUYS[reg] = combo_fn([BASE_BUY[x] for x in combo], "AND")
        add("and4", label, reg)

    print("\n== VOTE fusion ==")
    vote_sets = [
        ("core4", ["rsi30", "adx20", "ma200", "dd60"]),
        ("mom4", ["rsi30", "adx20", "macdh", "kdj20"]),
        ("value5", ["rsi30", "adx20", "ma200", "pe40", "dd60"]),
        ("mix6", ["rsi30", "adx20", "ma200", "macdh", "kdj20", "vol"]),
    ]
    for sname, keys in vote_sets:
        for k in range(2, len(keys) + 1):
            label = f"V{k}/{sname}"
            reg = f"VOTE{k}(" + "&".join(BASE_BUY[x] for x in keys) + ")"
            sf.sb.ALL_BUYS[reg] = combo_fn([BASE_BUY[x] for x in keys], "VOTE", k)
            r = add("vote", label, reg)
            if r:
                print(f"  {label:16s} TR {r['train_m']['cagr']*100:6.2f}%/"
                      f"{r['train_m']['max_dd']*100:6.1f}% OOS "
                      f"{r['oos_m']['cagr']*100:6.2f}%/{r['oos_m']['max_dd']*100:6.1f}%")

    print("\n== structured fusion: regime AND trigger ==")
    structured = [
        ("regime(adx+ma200) & (rsi|kdj|macdh)",
         ["adx20", "ma200"], ["rsi30", "kdj20", "macdh"]),
        ("regime(adx) & (rsi|kdj|macdh)",
         ["adx20"], ["rsi30", "kdj20", "macdh"]),
        ("regime(adx+ma200) & (rsi|kdj)",
         ["adx20", "ma200"], ["rsi30", "kdj20"]),
        ("regime(adx+ma200) & (rsi|macdh)",
         ["adx20", "ma200"], ["rsi30", "macdh"]),
        ("regime(adx+ma200) & (rsi|dd60)",
         ["adx20", "ma200"], ["rsi30", "dd60"]),
    ]
    for label, regime, triggers in structured:
        reg = "S(" + label + ")"
        rg = [BASE_BUY[x] for x in regime]
        tg = [BASE_BUY[x] for x in triggers]

        def fn(f, rg=rg, tg=tg):
            n = len(f["c"])
            rmasks = [sf.sb.ALL_BUYS[x](f) for x in rg]
            tmasks = [sf.sb.ALL_BUYS[x](f) for x in tg]
            return [all(m[i] for m in rmasks) and any(m[i] for m in tmasks)
                    for i in range(n)]
        sf.sb.ALL_BUYS[reg] = fn
        r = add("structured", label, reg)
        if r:
            print(f"  {label:40s} TR {r['train_m']['cagr']*100:6.2f}%/"
                  f"{r['train_m']['max_dd']*100:6.1f}% OOS "
                  f"{r['oos_m']['cagr']*100:6.2f}%/{r['oos_m']['max_dd']*100:6.1f}%")

    print("\n== fundamental fusion ==")
    for key, name in FUND.items():
        for partner in ("rsi<30", "rsi<30+adx>20"):
            reg = f"F({key}|{partner})"
            if partner == "rsi<30":
                pn = ["rsi<30"]
            else:
                pn = ["rsi<30", "adx>20"]
            sf.sb.ALL_BUYS[reg] = combo_fn([name] + pn, "AND")
            r = add("fund", f"{key}+{partner}", reg)
            if r:
                print(f"  {key:6s}+{partner:14s} TR {r['train_m']['cagr']*100:6.2f}%/"
                      f"{r['train_m']['max_dd']*100:6.1f}% OOS "
                      f"{r['oos_m']['cagr']*100:6.2f}%/{r['oos_m']['max_dd']*100:6.1f}%")

    print("\n== exit fusion (entry = rsi<30 & adx>20) ==")
    entry = "AND(rsi<30&adx>20)"
    sf.sb.ALL_BUYS[entry] = combo_fn(["rsi<30", "adx>20"], "AND")
    exits = [
        ("pos20", ["pos20>0.85"]),
        ("pos20|kdj", ["pos20>0.85", "kdj_j>100"]),
        ("pos20|macd", ["pos20>0.85", "macd_dead"]),
        ("pos20|ma20", ["pos20>0.85", "ma20<ma60"]),
        ("pos20|px200", ["pos20>0.85", "px<ma200"]),
        ("pos20|kdj|macd", ["pos20>0.85", "kdj_j>100", "macd_dead"]),
        ("pos20|kdj|ma20", ["pos20>0.85", "kdj_j>100", "ma20<ma60"]),
        ("pos20|macd|ma20", ["pos20>0.85", "macd_dead", "ma20<ma60"]),
        ("pos20|rsi70", ["pos20>0.85", "rsi>70"]),
    ]
    for label, names_ in exits:
        reg = "OR(" + "|".join(names_) + ")"
        sf.sb.SELLS[reg] = combo_sell_fn(names_)
        r = add("exit", label, entry, reg)
        if r:
            print(f"  {label:16s} TR {r['train_m']['cagr']*100:6.2f}%/"
                  f"{r['train_m']['max_dd']*100:6.1f}% OOS "
                  f"{r['oos_m']['cagr']*100:6.2f}%/{r['oos_m']['max_dd']*100:6.1f}%")

    # base reference
    base = run(feats, "AND(rsi<30&adx>20)", "pos20>0.85")
    results["base"] = {"train_m": met(base["train"]), "oos_m": met(base["oos"]),
                       "full_m": met(base["full"])}

    # ranking
    flat = []
    for bucket in ("and2", "and3", "and4", "vote", "structured", "fund"):
        for r in results[bucket]:
            rr = dict(r)
            rr["bucket"] = bucket
            rr["score"] = score(rr["train_m"])
            flat.append(rr)
    flat.sort(key=lambda x: x["score"], reverse=True)
    results["top_train"] = [
        {"label": r["label"], "bucket": r["bucket"], "score": round(r["score"], 4),
         "train": r["train_m"], "oos": r["oos_m"], "full": r["full_m"]}
        for r in flat[:25]]
    ok = [r for r in flat if r["oos_m"]["cagr"] > 0 and r["oos_m"]["max_dd"] > -0.25]
    results["top_oos"] = [
        {"label": r["label"], "bucket": r["bucket"], "score": round(r["score"], 4),
         "train": r["train_m"], "oos": r["oos_m"], "full": r["full_m"]}
        for r in sorted(ok, key=lambda x: x["oos_m"]["cagr"], reverse=True)[:15]]
    results["meta"] = {"n_configs": len(flat), "elapsed": round(time.time() - t0, 1),
                       "base_buy": "rsi<30 & adx>20",
                       "base_sell": "pos20>0.85"}

    print(f"\n== TOP 15 by train score ({len(flat)} valid configs) ==")
    for r in results["top_train"][:15]:
        print(f"  {r['label']:36s} TR {r['train']['cagr']*100:6.2f}%/"
              f"{r['train']['max_dd']*100:6.1f}% OOS "
              f"{r['oos']['cagr']*100:6.2f}%/{r['oos']['max_dd']*100:6.1f}% "
              f"FULL {r['full']['cagr']*100:6.2f}%/"
              f"{r['full']['max_dd']*100:6.1f}%")
    print("\nBASE rsi<30 & adx>20:", results["base"])

    with open(os.path.join(sf.OUT, "fusion_results.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1, default=str)
    print(f"\nsaved fusion_results.json in {time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()

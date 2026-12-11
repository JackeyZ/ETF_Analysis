"""Out-of-pool validation: the exact same strategy on 20 industry ETFs
that were NOT in the original training pool.

No parameter is re-optimised here. The only changes are:
  * universe = 20 new ETF products;
  * common test window = 2022-06-01..2026-09-30 (all 20 are listed by then).

The original 20-industry pool is run over the same window for a like-for-like
comparison. 10 bps/side, next-open execution, idle cash 2%.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import study_final as sf  # noqa: E402

# 20 products absent from the original training universe.  Several share a
# broad sector with the original pool (different product/geography), so this
# validates product-level robustness, not full industry independence.
NEW = [
    ("159928", "消费ETF汇添富"),
    ("159938", "医药ETF广发"),
    ("512070", "证券保险ETF易方达"),
    ("512400", "有色金属ETF南方"),
    ("512880", "证券ETF国泰"),
    ("512170", "医疗ETF华宝"),
    ("512760", "芯片ETF国泰"),
    ("515050", "通信ETF华夏"),
    ("512710", "军工龙头ETF富国"),
    ("159992", "创新药ETF银华"),
    ("159801", "芯片ETF广发"),
    ("159813", "半导体ETF鹏华"),
    ("159994", "通信ETF银华"),
    ("515980", "人工智能ETF华富"),
    ("159819", "人工智能ETF易方达"),
    ("515120", "创新药ETF广发"),
    ("513060", "恒生医疗ETF博时"),
    ("159865", "养殖ETF国泰"),
    ("159611", "电力ETF广发"),
    ("513330", "恒生互联网ETF华夏"),
]
NEW_CODES = [c for c, _ in NEW]
NEW_NAMES = dict(NEW)
START_NEW = "2022-06-01"


def met(m):
    return {k: round(m[k], 4) for k in
            ("cagr", "max_dd", "calmar", "sharpe", "sortino", "exposure",
             "trades", "win_rate", "avg_hold", "final")}


def main():
    orig = list(sf.IND_CODES)
    all_codes = orig + [c for c in NEW_CODES if c not in orig]
    sf.CODES = all_codes
    sf.NAMES = {**sf.NAMES, **NEW_NAMES}
    sf.sb.CODES = all_codes
    sf.sb.NAMES = sf.NAMES

    print("fetching hfq for new pool ...")
    prices = sf.fetch_hfq()
    feats = sf.sb.compute_features(prices, {c: [] for c in all_codes})
    for c in all_codes:
        sf.add_pro_features(feats[c]["f"], feats[c]["h"], feats[c]["l"])
    sf.register_conditions()
    sf.sb.ALL_BUYS["rsi_adx20"] = (lambda f: [
        a and b for a, b in zip(sf.sb._cmp(f["rsi14"], "<", 30),
                                sf.sb._cmp(f["adx"], ">", 20))])

    # first available date per new code (for the write-up)
    first = {c: feats[c]["dates"][0] for c in NEW_CODES if feats.get(c, {}).get("dates")}
    last = {c: feats[c]["dates"][-1] for c in NEW_CODES if feats.get(c, {}).get("dates")}
    print("new pool coverage:")
    for c in NEW_CODES:
        print(f"  {c} {NEW_NAMES[c]:20s} {first.get(c)}..{last.get(c)} rows={len(feats[c]['dates'])}")

    def run(codes, start, end):
        m = sf.simulate(feats, "rsi_adx20", "pos20>0.85", K=4, steps_in=2,
                        steps_out=1, add_gap=5, sell_gap=5, add_mode="drop5",
                        max_hold=120, start=start, end=end, codes=codes,
                        rank="dd120", cash_rate=0.02)
        return m

    res = {"new_pool": NEW, "start": START_NEW, "end": sf.CUTOFF,
           "first": first, "last": last, "results": {}}

    print("\n== new pool ==")
    nf = run(NEW_CODES, START_NEW, sf.CUTOFF)
    res["results"]["new_full"] = met(nf)
    res["results"]["new_full_detail"] = {
        "trades": [{k: t[k] for k in ("code", "entry", "exit", "pnl", "hold")}
                   for t in nf["trades_detail"]],
        "by_code": {}}
    for t in nf["trades_detail"]:
        d = res["results"]["new_full_detail"]["by_code"].setdefault(
            t["code"], {"n": 0, "win": 0, "sum_pnl": 0.0})
        d["n"] += 1
        d["win"] += 1 if t["pnl"] > 0 else 0
        d["sum_pnl"] += t["pnl"]
    for c, d in res["results"]["new_full_detail"]["by_code"].items():
        d["avg_pnl"] = round(d["sum_pnl"] / d["n"], 4)
    print("  full  ", res["results"]["new_full"])

    no = run(NEW_CODES, "2025-01-01", sf.CUTOFF)
    res["results"]["new_oos"] = met(no)
    print("  oos   ", res["results"]["new_oos"])

    # yearly returns of the new pool
    eq, dates = nf["eq"], nf["dates"]
    years = {}
    for d, v in zip(dates, eq):
        years.setdefault(d[:4], v)
        years[d[:4]] = v
    prev = 1.0
    yr = {}
    for y, v in sorted(years.items()):
        yr[y] = round(v / prev - 1, 4)
        prev = v
    res["results"]["new_yearly"] = yr
    print("  yearly", yr)

    print("\n== original pool, same window ==")
    of = run(orig, START_NEW, sf.CUTOFF)
    res["results"]["orig_same_window"] = met(of)
    print("  full  ", res["results"]["orig_same_window"])
    oo = run(orig, "2025-01-01", sf.CUTOFF)
    res["results"]["orig_same_window_oos"] = met(oo)
    print("  oos   ", res["results"]["orig_same_window_oos"])

    # original pool full sample (known reference, 2018-2026)
    ofull = run(orig, sf.START, sf.CUTOFF)
    res["results"]["orig_full"] = met(ofull)
    print("  full 2018-2026", res["results"]["orig_full"])

    # no re-optimisation: also show K=5 and cash=0 as sensitivity, not selection
    for label, kw in [("new_K5", {"K": 5}), ("new_cash0", {"cash_rate": 0.0})]:
        m = sf.simulate(feats, "rsi_adx20", "pos20>0.85", **{
            "K": kw.get("K", 4), "steps_in": 2, "steps_out": 1,
            "add_gap": 5, "sell_gap": 5, "add_mode": "drop5",
            "max_hold": 120, "start": START_NEW, "end": sf.CUTOFF,
            "codes": NEW_CODES, "rank": "dd120",
            "cash_rate": kw.get("cash_rate", 0.02)})
        res["results"][label] = met(m)
        print(f"  {label}", res["results"][label])

    with open(os.path.join(sf.OUT, "oos_pool_results.json"), "w",
              encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1, default=str)
    print("\nsaved oos_pool_results.json")


if __name__ == "__main__":
    main()

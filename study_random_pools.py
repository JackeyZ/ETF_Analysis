"""Random 20-ETF pools + semi-PIT broad pool.

Candidate set is built mechanically from the local DB:
  - has >=500 daily snapshots,
  - not in the original 20-industry pool / 5 benchmarks,
  - name matches a non-sunset industry keyword,
  - excludes broad/style/dividend/commodity/US/HK-broad and sunset names.

For a common window we require the K-line to start no later than 2021-12-01,
so every selected ETF has >=130 trading days by 2022-06-01.
No strategy parameter is re-optimised.
"""
import json
import os
import random
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import study_final as sf  # noqa: E402

START = "2022-06-01"
ORIG = list(sf.IND_CODES)
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "etf_peg.db")

INDUSTRY = ("消费", "医药", "医疗", "证券", "保险", "有色", "券商", "芯片", "通信",
            "军工", "创新药", "人工智能", "养殖", "电力", "互联网", "金融科技",
            "软件", "稀土", "电池", "机器人", "游戏", "传媒", "云计算", "光伏",
            "新能源", "半导体", "稀有金属", "港股通非银", "港股通科技", "恒生科技",
            "中韩半导体", "半导体设备", "科创芯片", "工业有色", "环保", "旅游",
            "物流", "机械", "汽车", "家电", "农业", "中药")
EXCLUDE = ("沪深300", "中证500", "中证1000", "中证2000", "中证800", "中证A500",
           "上证50", "上证180", "创业板", "科创50", "科创创业", "央企", "国企",
           "价值", "红利", "低波", "黄金", "白银", "标普", "纳指", "美股", "H股",
           "恒生指数", "港股通红利", "港股低波")
SUNSET = ("房地产", "地产", "煤炭", "钢铁", "建材", "水泥", "化工", "港口",
          "航运", "零售", "造纸")


def candidates():
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    price_path = os.path.join(sf.OUT, "prices_hfq.json")
    avail = set()
    if os.path.exists(price_path):
        try:
            pd = json.load(open(price_path, encoding="utf-8"))
            avail = {c for c, v in pd.items() if len(v.get("rows") or []) >= 200}
        except Exception:
            avail = set()
    rows = con.execute(
        "SELECT e.code, e.name, COUNT(d.d) FROM etf e "
        "JOIN etf_daily d ON d.etf_code=e.code GROUP BY e.code "
        "HAVING COUNT(d.d)>=500").fetchall()
    out = []
    for code, name, cnt in rows:
        if code in ORIG or code in sf.BENCH_CODES:
            continue
        if not any(k in name for k in INDUSTRY):
            continue
        if any(k in name for k in EXCLUDE) or any(k in name for k in SUNSET):
            continue
        if avail and code not in avail:
            continue
        out.append((code, name))
    return out


def met(m):
    return {k: round(m[k], 4) for k in
            ("cagr", "max_dd", "calmar", "sharpe", "sortino", "exposure",
             "trades", "win_rate", "avg_hold", "final")}


def main():
    cand = candidates()
    print("candidate count", len(cand))
    all_codes = ORIG + [c for c, _ in cand if c not in ORIG]
    sf.CODES = all_codes
    sf.NAMES = {**sf.NAMES, **dict(cand)}
    sf.sb.CODES = all_codes
    sf.sb.NAMES = sf.NAMES

    print("fetching hfq ...")
    prices = sf.fetch_hfq()
    feats = sf.sb.compute_features(prices, {c: [] for c in all_codes})
    for c in all_codes:
        sf.add_pro_features(feats[c]["f"], feats[c]["h"], feats[c]["l"])
    sf.register_conditions()
    sf.sb.ALL_BUYS["rsi_adx20"] = (lambda f: [
        a and b for a, b in zip(sf.sb._cmp(f["rsi14"], "<", 30),
                                sf.sb._cmp(f["adx"], ">", 20))])

    # Common-window eligible: listed by 2021-12-01 and still has data at 2026-09.
    eligible = []
    for c, n in cand:
        d = feats.get(c, {})
        ds = d.get("dates") or []
        if len(ds) >= 130 and ds[0] <= "2021-12-01" and ds[-1] >= "2026-09-01":
            eligible.append(c)
    print("eligible", len(eligible))
    if len(eligible) < 20:
        raise RuntimeError("not enough eligible ETFs")

    def run(codes):
        return sf.simulate(feats, "rsi_adx20", "pos20>0.85", K=4, steps_in=2,
                           steps_out=1, add_gap=5, sell_gap=5, add_mode="drop5",
                           max_hold=120, start=START, end=sf.CUTOFF,
                           codes=codes, rank="dd120", cash_rate=0.02)

    def bh(codes):
        return sf.basket_buyhold2(feats, codes, start=START, end=sf.CUTOFF)

    # A broader random test: all available industry ETFs (original + candidates),
    # not just the 27 new candidates.  This still excludes delisted products.
    eligible_all = []
    for c in ORIG + [x for x, _ in cand]:
        d = feats.get(c, {})
        ds = d.get("dates") or []
        if len(ds) >= 130 and ds[0] <= "2021-12-01" and ds[-1] >= "2026-09-01":
            eligible_all.append(c)
    print("eligible_all", len(eligible_all))

    out = {"candidates": len(cand), "eligible": len(eligible),
           "eligible_codes": eligible, "eligible_all": len(eligible_all),
           "start": START, "end": sf.CUTOFF,
           "pools": [], "pools_all": [], "summary": {},
           "summary_all": {}, "broad": {}}

    # 30 random 20-ETF pools
    for seed in range(1, 31):
        random.seed(seed)
        pool = random.sample(eligible, 20)
        m = run(pool)
        b = bh(pool)
        out["pools"].append({
            "seed": seed, "codes": pool,
            "strat": met(m), "bh": met(b),
            "excess_cagr": round(m["cagr"] - b["cagr"], 4),
        })
        print(seed, round(m["cagr"], 4), round(m["max_dd"], 4),
              "vs BH", round(b["cagr"], 4), "excess", round(m["cagr"]-b["cagr"], 4))

    # 30 random 20-pools from all available industry ETFs
    for seed in range(1, 31):
        random.seed(1000 + seed)
        pool = random.sample(eligible_all, 20)
        m = run(pool)
        b = bh(pool)
        out["pools_all"].append({
            "seed": 1000 + seed, "codes": pool,
            "strat": met(m), "bh": met(b),
            "excess_cagr": round(m["cagr"] - b["cagr"], 4),
        })

    def summarize(items):
        cg = sorted(x["strat"]["cagr"] for x in items)
        dd = sorted(x["strat"]["max_dd"] for x in items)
        ex = sorted(x["strat"]["cagr"] - x["bh"]["cagr"] for x in items)
        return {
            "n": len(items),
            "cagr_min": cg[0], "cagr_p10": cg[int(0.1 * len(cg))],
            "cagr_median": cg[len(cg) // 2], "cagr_p90": cg[int(0.9 * len(cg))],
            "cagr_max": cg[-1],
            "dd_median": dd[len(dd) // 2], "dd_worst": dd[0],
            "excess_median": ex[len(ex) // 2],
            "pct_cagr_gt_10": round(sum(1 for x in cg if x > 0.10) / len(cg), 3),
            "pct_cagr_gt_8": round(sum(1 for x in cg if x > 0.08) / len(cg), 3),
            "pct_negative": round(sum(1 for x in cg if x <= 0) / len(cg), 3),
            "pct_beat_bh": round(sum(1 for x in ex if x > 0) / len(ex), 3),
        }
    out["summary"] = summarize(out["pools"])
    out["summary_all"] = summarize(out["pools_all"])
    print("summary_all", out["summary_all"])
    # keep the old per-pool summary below for compatibility
    cagrs = sorted(x["strat"]["cagr"] for x in out["pools"])
    dds = sorted(x["strat"]["max_dd"] for x in out["pools"])
    exc = sorted(x["excess_cagr"] for x in out["pools"])
    print("summary", out["summary"])

    # Semi-PIT broad pool: all eligible products (not a fixed 20) over same window.
    bm = run(eligible)
    bb = bh(eligible)
    out["broad"] = {"n": len(eligible), "strat": met(bm), "bh": met(bb),
                    "excess_cagr": round(bm["cagr"] - bb["cagr"], 4)}
    print("broad", out["broad"])

    with open(os.path.join(sf.OUT, "random_pools_results.json"), "w",
              encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, default=str)
    print("saved random_pools_results.json")


if __name__ == "__main__":
    main()

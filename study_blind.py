"""Build a blind-test folder for an offline subagent.

Only information available at each as_of date is exported. Forward returns
are written to a separate answer key that the subagent never sees.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import study_final as sf  # noqa: E402

DATES = ["2021-06-30", "2021-12-31", "2022-06-30", "2022-12-30",
         "2023-06-30", "2023-12-29", "2024-06-28", "2024-12-31",
         "2025-06-30", "2025-12-31", "2026-06-30"]
FOLDER = os.path.join(sf.OUT, "blind_final")


def val(f, key, i, nd=4):
    v = f.get(key)
    if not v:
        return None
    x = v[i]
    if x is None:
        return None
    return round(float(x), nd)


def main():
    os.makedirs(FOLDER, exist_ok=True)
    prices = sf.fetch_hfq()
    pit = sf.load_pit()
    feats = sf.sb.compute_features(prices, pit)
    for c in sf.CODES:
        sf.add_pro_features(feats[c]["f"], feats[c]["h"], feats[c]["l"])
    sf.register_conditions()

    snapshots = {"universe": [{"code": c, "name": sf.NAMES[c]} for c in sf.CODES],
                 "as_of_dates": DATES,
                 "buy_rule": "RSI14 < 30 AND ADX14 > 20",
                 "sell_rule": "pos20 > 0.85 (price in top 15% of 20-day range)",
                 "time_stop": "120 trading days",
                 "notes": "All values computed with data on or before as_of only.",
                 "snapshots": []}
    key = {"dates": []}

    for dt in DATES:
        rows, keyrow = [], []
        for c in sf.CODES:
            d = feats[c]
            i = None
            for j, x in enumerate(d["dates"]):
                if x <= dt:
                    i = j
                else:
                    break
            if i is None or i < 130:
                continue
            f = d["f"]
            if f["rsi14"][i] is None or f["adx"][i] is None:
                continue
            row = {"code": c, "name": sf.NAMES[c], "close": round(d["c"][i], 3),
                   "rsi14": val(f, "rsi14", i, 2), "adx14": val(f, "adx", i, 2),
                   "pos20": val(f, "pos20", i), "dd60": val(f, "dd60", i),
                   "dd120": val(f, "dd120", i), "pe_pct250": val(f, "pe_pct250", i),
                   "peg": val(f, "peg", i, 3), "g_ttm": val(f, "g_ttm", i),
                   "div_yield": val(f, "div_yield", i),
                   "px_ma200": val(f, "px_ma200", i)}
            rows.append(row)
            buy = bool(f["rsi14"][i] < 30 and f["adx"][i] > 20)
            sell = bool(f["pos20"][i] is not None and f["pos20"][i] > 0.85)
            fwd20 = fwd60 = None
            if i + 1 < len(d["dates"]):
                entry = d["o"][i + 1]
                j20 = min(i + 21, len(d["dates"]) - 1)
                j60 = min(i + 61, len(d["dates"]) - 1)
                fwd20 = round(d["c"][j20] / entry - 1, 4)
                fwd60 = round(d["c"][j60] / entry - 1, 4)
            keyrow.append({"code": c, "buy": buy, "sell": sell,
                           "fwd20": fwd20, "fwd60": fwd60})
        buys = [x["code"] for x in keyrow if x["buy"]]
        fwd60s = [x["fwd60"] for x in keyrow if x["fwd60"] is not None]
        key["dates"].append({"as_of": dt, "true_buys": buys,
                             "basket_fwd60": round(sum(fwd60s) / len(fwd60s), 4)
                             if fwd60s else None,
                             "rows": keyrow})
        snapshots["snapshots"].append({"as_of": dt, "rows": rows})

    with open(os.path.join(FOLDER, "snapshots.json"), "w", encoding="utf-8") as f:
        json.dump(snapshots, f, ensure_ascii=False, indent=1)
    with open(os.path.join(sf.OUT, "blind_answer_key_final.json"), "w",
              encoding="utf-8") as f:
        json.dump(key, f, ensure_ascii=False, indent=1)

    strategy = """# 盲测策略（最终版）

标的：snapshots.json 中的 25 只 ETF（5 个基准 + 20 个非夕阳行业）。
所有指标只能用 `as_of` 当天及之前的数据。

买入（同时满足）：
  RSI14 < 30
  ADX14 > 20
  若有多只候选，按 dd120 最负（跌得最多）优先，最多同时持有 4 只。

卖出（任一满足）：
  pos20 > 0.85   即收盘价处于过去 20 日最高最低区间的上方 15%
  持有满 120 个交易日

执行：as_of 收盘出信号，下一个交易日开盘成交，单边成本 10bp。
空仓资金按年化 2% 的债券基金计息。
不允许止损（回测显示止损会降低年化）。
"""
    with open(os.path.join(FOLDER, "strategy.md"), "w", encoding="utf-8") as f:
        f.write(strategy)
    readme = """READ ONLY FILES IN THIS FOLDER.
NO INTERNET. NO WEB SEARCH. NO NEWS. NO DATA AFTER each snapshot's as_of.
Do not read files outside this folder.

Task: for every as_of in snapshots.json, apply strategy.md using ONLY the
values in that snapshot. Track a hypothetical portfolio (start cash=1.0,
max 4 names). For each date output:
  {"as_of":"...", "buys":[{"code":"...","reason":"rsi=.. adx=.."}],
   "sells":[{"code":"...","reason":"pos20=.."}],
   "holdings_after":["..."], "notes":"short assessment"}
Return ONE JSON object {"results":[...], "overall":"..."} in your final answer.
Do not use future prices, future news, or the answer key.
"""
    with open(os.path.join(FOLDER, "README.txt"), "w", encoding="utf-8") as f:
        f.write(readme)
    print(f"wrote {len(DATES)} snapshots, {sum(len(s['rows']) for s in snapshots['snapshots'])} rows")
    print("folder:", FOLDER)


def fwd60(d, i):
    return None


if __name__ == "__main__":
    main()

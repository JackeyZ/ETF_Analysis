"""Build the offline blind-test folder for a fundamental ETF strategy.

The subagent gets ONLY what was knowable at each as_of date:
  valuation (PE, PEG, PE percentile over 1y/2y/3y of its own history),
  earnings growth, dividend yield, analyst coverage / upgrades / target-price
  upside / forecast growth, all aggregated from the ETF's disclosed holdings.
Forward returns go to a separate answer key the subagent never sees.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import study_fund_data as fd  # noqa: E402
import study_fund_events as se  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUT = fd.OUT
FOLDER = os.path.join(OUT, "fund_blind")
DATES = ["2019-06-28", "2019-12-31", "2020-06-30", "2020-12-31",
         "2021-06-30", "2021-12-31", "2022-06-30", "2022-12-30",
         "2023-06-30", "2023-12-29", "2024-06-28", "2024-12-31",
         "2025-06-30", "2025-12-31"]
HORIZONS = se.HORIZONS

KEYS = ("pe", "peg", "g_ttm", "g_deduct", "div_yield", "pb", "ps",
        "pe_pct250", "pe_pct500", "pe_pct750", "cov", "upg", "tp_upside", "eps_g")


def rnd(v, nd=4):
    return None if v is None else round(float(v), nd)


def main():
    os.makedirs(FOLDER, exist_ok=True)
    feats = se.build()

    snapshots, key = [], {"dates": []}
    for d in DATES:
        rows = []
        for c in fd.CODES:
            f = feats[c]
            i = None
            for j, x in enumerate(f["dates"]):
                if x <= d:
                    i = j
                else:
                    break
            if i is None:
                continue
            rows.append({"code": c, "name": fd.NAMES[c], "style": fd.GROUP[c],
                         **{k: rnd(f[k][i]) for k in KEYS}})
            krow = {"code": c}
            for h, label in HORIZONS:
                r = se.fwd(f, i, h)
                krow[label] = rnd(se.ann(r, h), 4) if r is not None else None
            key["dates"].append({"as_of": d, "code": c, **krow})
        snapshots.append({"as_of": d, "n_candidates": len(rows), "rows": rows})
        pool = {}
        for h, label in HORIZONS:
            col = [x[label] for x in key["dates"]
                   if x["as_of"] == d and x[label] is not None]
            pool[label] = rnd(sum(col) / len(col), 4) if col else None
        key.setdefault("pool", []).append({"as_of": d, **{k: v for k, v in pool.items()}})
        print(f"  snapshot {d}: {len(rows)} candidates")

    with open(os.path.join(FOLDER, "snapshots.json"), "w", encoding="utf-8") as f:
        json.dump({"as_of_dates": DATES, "snapshots": snapshots}, f,
                  ensure_ascii=False, indent=1)
    with open(os.path.join(OUT, "fund_blind_key.json"), "w", encoding="utf-8") as f:
        json.dump(key, f, ensure_ascii=False, indent=1)

    strategy = """# 任务：只用手头的基本面快照，挑出未来值得长期持有的 ETF

## 约束（必须遵守）
1. 只能使用 snapshots.json 里每个 as_of 当天的数值。这些数值都是当天及以前
   已公开的信息（财报按公告日对齐、研报按发布日期对齐、持仓按披露滞后 60 天）。
2. 禁止联网、禁止搜索、禁止查看新闻、禁止读取本文件夹之外的任何文件。
3. 禁止使用 as_of 之后才会知道的信息（禁止"未来函数"）。你无法知道后续涨跌，
   也不要去猜 2024-2026 年的行情。
4. 每个 as_of 独立决策，不要用后一个 as_of 的信息回头修改前一个。

## 可用字段
- pe / pb / ps：ETF 按持仓加权的市盈率、市净率、市销率（TTM）。
- peg：pe / 净利润增速（百分数）。
- g_ttm：持仓加权归母净利润 TTM 同比增速，单位 %（-20 表示 -20%）。
- g_deduct：扣非净利润同比增速，单位 %。
- div_yield：股息率，单位 %。
- pe_pct250 / pe_pct500 / pe_pct750：当前 PE 在该 ETF 自身过去 1/2/3 年
  历史中的分位（0=历史最低，1=历史最高）。
- cov：研报覆盖率 = 前 90 天内被券商研报覆盖的持仓权重占比（0-1）。
- upg：评级净变动 = 上调家数占比 - 下调家数占比（-1..1）。
- tp_upside：目标价空间 = 持仓加权（券商目标价中位数 / 现价 - 1）。
- eps_g：盈利预测增速 = 持仓加权（研报预测 EPS 中位数 / 上年 EPS - 1）。
- style：行业/主题标签，用于避免把仓位全押在同一个行业。

## 决策要求
对每个 as_of 输出 3-5 只 ETF。选择逻辑必须是基本面的、可复述的、参数固定的，
例如"PE 分位 < 30% 且 目标价空间 > 20%，按目标价空间排序取前 4"。
不要为了好看而事后调整规则；把规则写清楚，让它能在下一个 as_of 原样复用。

## 输出格式（最终回答只输出这一个 JSON）
{"rule": "一句话说明你的固定规则",
 "picks": [{"as_of": "2019-06-28",
            "codes": ["512880", "..."],
            "why": "每只一行：pe_pct500=.., tp_upside=.., g_ttm=.."}],
 "notes": "规则在哪些情形下会失灵"}
"""
    with open(os.path.join(FOLDER, "strategy.md"), "w", encoding="utf-8") as f:
        f.write(strategy)
    readme = """READ ONLY FILES IN THIS FOLDER (snapshots.json + strategy.md).
NO INTERNET. NO WEB SEARCH. NO NEWS. NO FILES OUTSIDE THIS FOLDER.
NO INFORMATION DATED AFTER EACH SNAPSHOT'S as_of.

Deliverable: one JSON object as described at the end of strategy.md.
You will be scored out-of-sample against realised forward returns that are NOT
in this folder, so do not try to recall market history; apply the rule.
"""
    with open(os.path.join(FOLDER, "README.txt"), "w", encoding="utf-8") as f:
        f.write(readme)
    print("folder:", FOLDER)


if __name__ == "__main__":
    main()

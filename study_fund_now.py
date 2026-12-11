"""What the recommended fundamental rules say to buy at the latest date."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import study_fund_data as fd  # noqa: E402
import study_fund_events as se  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUT = fd.OUT


def main():
    feats = se.build()
    cal = sorted({d for c in fd.CODES for d in feats[c]["dates"]})
    asof = cal[-1]
    print(f"as_of = {asof}\n")
    rows = []
    for c in fd.CODES:
        f = feats[c]
        i = len(f["dates"]) - 1
        if f["dates"][i] < asof:
            continue
        rows.append({
            "code": c, "name": fd.NAMES[c], "group": fd.GROUP[c],
            "pe": f["pe"][i], "peg": f["peg"][i], "g_ttm": f["g_ttm"][i],
            "dy": f["div_yield"][i], "pct500": f["pe_pct500"][i],
            "cov": f["cov"][i], "tp": f["tp_upside"][i], "eps_g": f["eps_g"][i]})

    def show(title, sel):
        print(f"== {title}")
        for r in sel:
            print(f"  {r['name']:18s} PE={_f(r['pe'], '6.1f')} "
                  f"PEG={_f(r['peg'], '4.2f')} "
                  f"增速={_f(_pct(r['g_ttm']), '6.1f')}% 股息={_f(_pct(r['dy']), '5.2f')}% "
                  f"PE分位={_f(r['pct500'], '5.2f')} 覆盖={_f(r['cov'], '5.2f')} "
                  f"目标价={_f(_pct(r['tp']), '6.1f')}% 预测={_f(_pct(r['eps_g']), '6.1f')}%")

    long_hold = [r for r in rows
                 if r["pe"] and 0 < r["pe"] < 40 and r["pct500"] is not None
                 and r["pct500"] < 0.70 and r["group"] not in
                 ("光伏", "医药", "创新药", "食品饮料", "农业", "新能源车", "新能源")]
    long_hold.sort(key=lambda r: (r["pct500"] or 9))
    show("长期持有候选（PE<40 且 PE分位2Y<70%，剔除弱势行业）", long_hold[:14])

    rot = [r for r in rows if r["tp"] is not None and r["tp"] > 0.20
           and r["cov"] is not None and 0.30 <= r["cov"] <= 0.85]
    rot.sort(key=lambda r: -r["tp"])
    show("\n6个月轮动候选（覆盖30-85% 且 目标价空间>20%，按目标价排序）", rot[:8])

    cheap = [r for r in rows if r["pe"] and 0 < r["pe"] < 15]
    cheap.sort(key=lambda r: r["pe"])
    show("\n极低 PE（<15）", cheap[:10])

    with open(os.path.join(OUT, "fund_now.json"), "w", encoding="utf-8") as fp:
        json.dump({"as_of": asof, "rows": rows,
                   "long_hold": [r["code"] for r in long_hold[:14]],
                   "rotate": [r["code"] for r in rot[:8]]}, fp, ensure_ascii=False)


def _pct(v):
    return None if v is None else v * 100


def _f(v, fmt):
    return "  -  " if v is None else format(v, fmt)


if __name__ == "__main__":
    main()

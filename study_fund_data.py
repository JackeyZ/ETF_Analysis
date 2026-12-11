"""Fundamental (valuation / earnings / analyst) data build for non-sunset ETFs.

Outputs (all cached under study_out/):
  fund_prices.json   后复权 daily bars per ETF (Tencent hfq, verified equal to
                     Eastmoney fqt=2 returns on the overlapping codes).
  fund_pit.json      point-in-time valuation rows from etf_daily basis='pit'.
  fund_analyst.json  ETF-level analyst factors built from `report` (publish_date
                     is point in time) weighted by the latest *already
                     disclosed* holdings of each ETF.

All series are causal: a value on date d only uses information published on or
before d.
"""
import bisect
import json
import os
import sqlite3
import sys
import time
import urllib.request
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "study_out")
DB = os.path.join(ROOT, "etf_peg.db")
CUTOFF = "2026-12-10"
START = "2013-01-01"

BENCH = [
    ("510300", "沪深300ETF", "宽基"),
    ("510500", "中证500ETF", "宽基"),
    ("159915", "创业板ETF", "宽基"),
    ("510050", "上证50ETF", "宽基"),
    ("512100", "中证1000ETF", "宽基"),
    ("588000", "科创50ETF", "宽基"),
    ("159920", "恒生ETF", "宽基"),
    ("512890", "红利低波ETF", "红利"),
    ("510880", "红利ETF", "红利"),
    ("515080", "中证红利ETF", "红利"),
]
INDUSTRY = [
    ("512660", "军工ETF", "军工"),
    ("512710", "军工龙头ETF", "军工"),
    ("512880", "证券ETF", "非银"),
    ("512000", "券商ETF", "非银"),
    ("512800", "银行ETF", "银行"),
    ("512480", "半导体ETF", "半导体"),
    ("159995", "芯片ETF", "半导体"),
    ("512760", "芯片ETF国泰", "半导体"),
    ("513050", "中概互联网ETF", "互联网"),
    ("513180", "恒生科技ETF", "互联网"),
    ("513020", "港股科技ETF", "互联网"),
    ("159869", "游戏ETF", "传媒"),
    ("512980", "传媒ETF", "传媒"),
    ("515030", "新能源车ETF", "新能源车"),
    ("159755", "电池ETF", "新能源车"),
    ("516090", "新能源ETF", "新能源"),
    ("515790", "光伏ETF", "光伏"),
    ("562550", "绿电ETF", "电力"),
    ("159611", "电力ETF", "电力"),
    ("516510", "云计算ETF", "计算机"),
    ("159852", "软件ETF", "计算机"),
    ("516650", "有色金属ETF", "有色"),
    ("512400", "有色金属ETF南方", "有色"),
    ("516150", "稀土ETF", "有色"),
    ("515650", "消费50ETF", "消费"),
    ("159928", "消费ETF", "消费"),
    ("512690", "酒ETF", "食品饮料"),
    ("512010", "医药ETF", "医药"),
    ("512170", "医疗ETF", "医药"),
    ("159570", "港股通创新药ETF", "创新药"),
    ("159992", "创新药ETF", "创新药"),
    ("515880", "通信ETF", "通信"),
    ("515050", "通信ETF华夏", "通信"),
    ("562500", "机器人ETF", "机器人"),
    ("515070", "人工智能ETF", "AI"),
    ("515980", "人工智能ETF华富", "AI"),
    ("561310", "消电ETF", "消费电子"),
    ("159865", "养殖ETF", "农业"),
]
ALL = BENCH + INDUSTRY
CODES = [c for c, _, _ in ALL]
NAMES = {c: n for c, n, _ in ALL}
GROUP = {c: g for c, _, g in ALL}
KIND = {c: ("宽基" if c in {x for x, _, _ in BENCH if _ == "宽基"} else "行业")
        for c, _, _ in ALL}


# --------------------------------------------------------------------------- #
# prices
# --------------------------------------------------------------------------- #
def tencent_rows(code, start, end, count=500):
    sym = ("sz" if code.startswith("1") else "sh") + code
    url = ("https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get?"
           f"param={sym},day,{start},{end},{count},hfq")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    raw = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
    payload = json.loads(raw)
    node = (payload.get("data") or {})
    if not isinstance(node, dict):
        return []
    node = node.get(sym) or {}
    return node.get("hfqday") or node.get("day") or []


def fetch_prices(force=False):
    path = os.path.join(OUT, "fund_prices.json")
    data = {}
    if os.path.exists(path) and not force:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    todo = [c for c in CODES if c not in data or len(data[c]["rows"]) < 300]
    print(f"fetch: {len(todo)} of {len(CODES)} codes need prices")
    for code in todo:
        merged = {}
        for year in range(2013, 2027):
            for attempt in range(3):
                try:
                    rows = tencent_rows(code, f"{year}-01-01", f"{year}-12-31")
                    break
                except Exception as exc:  # noqa: BLE001
                    print(f"  retry {code} {year} #{attempt + 1} {type(exc).__name__}")
                    time.sleep(1.2 * (attempt + 1))
                    rows = []
            for r in rows:
                d = r[0]
                if d > CUTOFF or d < START:
                    continue
                merged[d] = {"d": d, "o": float(r[1]), "c": float(r[2]),
                             "h": float(r[3]), "l": float(r[4]), "v": float(r[5])}
            time.sleep(0.12)
        rows = [merged[d] for d in sorted(merged)]
        if len(rows) < 200:
            raise RuntimeError(f"{code}: only {len(rows)} hfq rows")
        data[code] = {"name": NAMES[code], "group": GROUP[code],
                      "source": "tencent hfq", "rows": rows}
        print(f"  {code} {NAMES[code]:16s} {len(rows):5d} {rows[0]['d']}..{rows[-1]['d']}")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    return data


# --------------------------------------------------------------------------- #
# point-in-time valuation
# --------------------------------------------------------------------------- #
def load_pit():
    path = os.path.join(OUT, "fund_pit.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if all(c in data for c in CODES):
            return data
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    marks = ",".join("?" for _ in CODES)
    rows = con.execute(
        f"""SELECT d, etf_code, pe, pb, ps, div_yield, g_ttm, g_deduct,
                   deduct_pe, peg, deduct_peg, report_date, coverage
            FROM etf_daily
            WHERE basis='pit' AND d<=? AND etf_code IN ({marks})
            ORDER BY etf_code, d""", (CUTOFF, *CODES)).fetchall()
    con.close()
    cols = ("pe", "pb", "ps", "div_yield", "g_ttm", "g_deduct", "deduct_pe",
            "peg", "deduct_peg", "report_date", "coverage")
    out = {c: [] for c in CODES}
    for r in rows:
        out[r["etf_code"]].append({"d": r["d"], **{k: r[k] for k in cols}})
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    return out


# --------------------------------------------------------------------------- #
# analyst factors (report.publish_date is point in time)
# --------------------------------------------------------------------------- #
BUY_LEVEL = {"买入": 1, "强烈推荐": 1, "推荐": 2, "增持": 2, "谨慎推荐": 2,
             "谨慎增持": 2, "谨慎买入": 2, "BUY": 1, "持有": 3, "中性": 3,
             "HOLD": 3, "减持": 4, "卖出": 4, "SELL": 4}


def load_reports():
    """Per stock: sorted publish dates + analyst numbers, ready for bisect."""
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        """SELECT stock_code, publish_date, rating, last_rating, target_price,
                  eps_y1, eps_last, year_1
           FROM report WHERE publish_date<=? ORDER BY stock_code, publish_date""",
        (CUTOFF,)).fetchall()
    con.close()
    per = defaultdict(lambda: {"d": [], "upg": [], "tp": [], "g": []})
    for r in rows:
        p = per[r["stock_code"]]
        p["d"].append(r["publish_date"])
        lv = BUY_LEVEL.get((r["rating"] or "").strip())
        lv0 = BUY_LEVEL.get((r["last_rating"] or "").strip())
        # every list stays index-aligned with p["d"]; missing -> None
        p["upg"].append(lv0 - lv if (lv is not None and lv0 is not None) else None)
        p["tp"].append(float(r["target_price"]) if r["target_price"] else None)
        p["g"].append(float(r["eps_y1"]) / float(r["eps_last"]) - 1
                      if (r["eps_y1"] and r["eps_last"] and float(r["eps_last"]) > 0)
                      else None)
    return {k: v for k, v in per.items()}


def load_holding():
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    marks = ",".join("?" for _ in CODES)
    rows = con.execute(
        f"""SELECT etf_code, report_date, stock_code, weight
            FROM holding WHERE etf_code IN ({marks}) AND weight>0
            ORDER BY etf_code, report_date""", CODES).fetchall()
    con.close()
    out = defaultdict(lambda: defaultdict(list))
    for r in rows:
        out[r["etf_code"]][r["report_date"]].append((r["stock_code"], r["weight"]))
    return out


def stock_close_map():
    """Last available unadjusted close per stock per month end (for TP upside)."""
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    rows = con.execute(
        "SELECT trade_date, code, close FROM stock_pe WHERE close IS NOT NULL "
        "AND trade_date>=?", ("2020-01-01",)).fetchall()
    con.close()
    m = defaultdict(dict)
    for d, code, close in rows:
        m[code][d] = close
    out = {}
    for code, series in m.items():
        ds = sorted(series)
        out[code] = (ds, [series[d] for d in ds])
    return out


def monthly_ends(dates):
    out = []
    for i, d in enumerate(dates):
        if i + 1 == len(dates) or dates[i + 1][:7] != d[:7]:
            out.append(d)
    return out


def load_analyst():
    path = os.path.join(OUT, "fund_analyst.json")
    if not os.path.exists(path):
        build_analyst(fetch_prices())
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def build_analyst(prices):
    path = os.path.join(OUT, "fund_analyst.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    print("building analyst factors ...")
    rep = load_reports()
    hold = load_holding()
    close = stock_close_map()
    cal = sorted({r["d"] for r in prices[next(iter(prices))]["rows"]})
    asofs = [d for d in monthly_ends(cal) if d >= "2019-01-01"]
    out = {}
    for code in CODES:
        periods = hold.get(code)
        rows = []
        for asof in asofs:
            # latest holdings disclosed at least 60 days before as_of
            avail = [rd for rd in (periods or {}) if rd <= shift(asof, -60)]
            if not avail:
                rows.append({"d": asof})
                continue
            rd = max(avail)
            basket = periods[rd]
            tot = sum(w for _, w in basket) or 1.0
            cov = upg = tpu = g = 0.0
            w_cov = w_upg = w_tp = w_g = 0.0
            n = 0
            for sc, w in basket:
                p = rep.get(sc)
                if not p:
                    continue
                i = bisect.bisect_right(p["d"], asof)
                if i == 0:
                    continue
                lo = bisect.bisect_left(p["d"], shift(asof, -91))
                if i > lo:
                    wn = w / tot
                    cov += wn
                    n += i - lo
                    ups = [x for x in p["upg"][lo:i] if x is not None]
                    if ups:
                        w_upg += wn
                        upg += wn * ((sum(1 for x in ups if x > 0)
                                      - sum(1 for x in ups if x < 0)) / len(ups))
                    tps = [x for x in p["tp"][lo:i] if x is not None]
                    cl = close.get(sc)
                    if tps and cl:
                        ds, vals = cl
                        j = bisect.bisect_right(ds, asof)
                        if j:
                            px = vals[j - 1]
                            if px and px > 0:
                                tps.sort()
                                # target_price is NOT split adjusted in the source;
                                # winsorise so a 10-for-4 bonus cannot fake +170%
                                up = tps[len(tps) // 2] / px - 1
                                up = max(-0.50, min(up, 0.60))
                                w_tp += wn
                                tpu += wn * up
                    gs = [x for x in p["g"][lo:i] if x is not None]
                    if gs:
                        gs.sort()
                        w_g += wn
                        g += wn * gs[len(gs) // 2]
            rows.append({"d": asof,
                         "cov": round(cov, 4),
                         "n_rep": n,
                         "upg": round(upg / w_upg, 4) if w_upg else None,
                         "tp_upside": round(tpu / w_tp, 4) if w_tp else None,
                         "eps_g": round(g / w_g, 4) if w_g else None,
                         "hold_rd": rd,
                         "n_hold": len(basket)})
        out[code] = rows
        print(f"  analyst {code} {NAMES[code]:16s} months={len(rows)} "
              f"cov_last={rows[-1].get('cov')}")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    return out


def shift(date, days):
    from datetime import date as D, timedelta
    y, m, d = map(int, date.split("-"))
    return (D(y, m, d) + timedelta(days=days)).isoformat()


def main():
    os.makedirs(OUT, exist_ok=True)
    prices = fetch_prices()
    print(f"prices: {len(prices)} codes, "
          f"{sum(len(v['rows']) for v in prices.values())} bars")
    pit = load_pit()
    print(f"pit rows: {sum(len(v) for v in pit.values())}")
    ana = build_analyst(prices)
    print(f"analyst rows: {sum(len(v) for v in ana.values())}")


if __name__ == "__main__":
    main()

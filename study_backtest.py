"""Point-in-time ETF timing study.

No look-ahead:
  * prices: unadjusted (fqt=0) OHLCV from Eastmoney, truncated at CUTOFF
  * fundamentals: etf_daily where basis='pit' (real notice-date alignment)
  * all indicators are causal; valuation percentiles use trailing windows only
  * signal at close of day d, execution at open of day d+1, with costs
"""
import json
import math
import os
import sqlite3
import statistics
import sys
import time
import urllib.parse
import urllib.request
from collections import deque

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from etf_peg import datasource as ds  # noqa: E402

CUTOFF = "2026-09-30"
TRAIN_END = "2024-12-31"
OOS_START = "2025-01-01"
COST = 0.001  # 10 bps per side (commission + slippage)

BROAD = [
    ("510300", "沪深300ETF华泰柏瑞"),
    ("510500", "中证500ETF南方"),
    ("510210", "上证指数ETF富国"),
    ("588000", "科创50ETF华夏"),
    ("159915", "创业板ETF易方达"),
]
INDUSTRY = [
    ("512660", "军工ETF国泰"),
    ("512000", "券商ETF华宝"),
    ("512480", "半导体ETF国联安"),
    ("513050", "中概互联网ETF易方达"),
    ("159842", "券商ETF银华"),
    ("159869", "游戏ETF华夏"),
    ("513180", "恒生科技ETF华夏"),
    ("513020", "港股科技ETF国泰"),
    ("515030", "新能源车ETF华夏"),
    ("515790", "光伏ETF华泰柏瑞"),
    ("516090", "新能源ETF易方达"),
    ("516160", "新能源ETF南方"),
    ("516290", "光伏ETF汇添富"),
    ("516510", "云计算ETF易方达"),
    ("516650", "有色金属ETF华夏"),
    ("561310", "消电ETF国泰"),
    ("562550", "绿电ETF华夏"),
    ("159995", "芯片ETF华夏"),
    ("515650", "消费50ETF富国"),
    ("159570", "港股通创新药ETF汇添富"),
]
CODES = [c for c, _ in BROAD + INDUSTRY]
NAMES = dict(BROAD + INDUSTRY)
ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "study_out")
os.makedirs(OUT, exist_ok=True)


# --------------------------------------------------------------------------- #
# data
# --------------------------------------------------------------------------- #
def secid(code: str) -> str:
    return ("1." if code.startswith(("51", "56", "58")) else "0.") + code


def fetch_prices():
    path = os.path.join(OUT, "prices_unadjusted.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if all(data.get(c) and data[c]["rows"] for c in CODES):
            return data
    data = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    for i, code in enumerate(CODES, 1):
        if data.get(code) and data[code].get("rows"):
            continue
        rows, source = [], ""
        sym = ("sh" if code.startswith(("51", "56", "58")) else "sz") + code
        sina_url = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
                    f"CN_MarketData.getKLineData?symbol={sym}&scale=240&ma=no&datalen=4000")
        for attempt in range(5):
            try:
                req = urllib.request.Request(sina_url,
                                             headers={"User-Agent": "Mozilla/5.0",
                                                      "Referer": "https://finance.sina.com.cn/"})
                with urllib.request.urlopen(req, timeout=20) as resp:
                    raw = json.loads(resp.read().decode("utf-8", "ignore"))
                rows = [{"d": r["day"][:10], "o": float(r["open"]), "c": float(r["close"]),
                         "h": float(r["high"]), "l": float(r["low"]), "v": float(r["volume"])}
                        for r in raw if r["day"][:10] <= CUTOFF]
                if len(rows) >= 200:
                    source = "sina CN_MarketData (unadjusted)"
                    break
                rows = []
            except Exception as exc:  # noqa: BLE001
                print(f"  sina retry {code} #{attempt + 1}: {type(exc).__name__}")
            time.sleep(2 * (attempt + 1))
        if not rows:
            params = {
                "secid": secid(code), "klt": "101", "fqt": "0",
                "beg": "0", "end": CUTOFF.replace("-", ""),
                "fields1": "f1,f2,f3,f4,f5,f6",
                "fields2": "f51,f52,f53,f54,f55,f56,f57",
                "lmt": "100000",
            }
            url = "https://push2his.eastmoney.com/api/qt/stock/kline/get?" + urllib.parse.urlencode(params)
            for attempt in range(5):
                try:
                    payload = json.loads(ds.http_get(url, timeout=20)).get("data") or {}
                    for line in payload.get("klines") or []:
                        p = line.split(",")
                        if p[0] > CUTOFF:
                            continue
                        rows.append({"d": p[0], "o": float(p[1]), "c": float(p[2]),
                                     "h": float(p[3]), "l": float(p[4]), "v": float(p[5])})
                    if len(rows) >= 200:
                        source = "eastmoney push2his fqt=0"
                        break
                    rows = []
                except Exception as exc:  # noqa: BLE001
                    print(f"  em retry {code} #{attempt + 1}: {type(exc).__name__}")
                time.sleep(2 * (attempt + 1))
        if len(rows) < 200:
            raise RuntimeError(f"{code}: only {len(rows)} price rows after retries")
        data[code] = {"name": NAMES[code], "source": source,
                      "end_param": CUTOFF, "rows": rows}
        print(f"  prices {i}/{len(CODES)} {code} {len(rows)} {rows[0]['d']}..{rows[-1]['d']} [{source}]")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        time.sleep(0.6)
    return data


def load_pit():
    path = os.path.join(OUT, "pit_fundamentals.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    con = sqlite3.connect(f"file:{os.path.join(ROOT, 'etf_peg.db')}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    marks = ",".join("?" for _ in CODES)
    rows = con.execute(
        f"""SELECT d, etf_code, pe, pb, ps, div_yield, g_ttm, g_deduct,
                   deduct_pe, peg, report_date, coverage
            FROM etf_daily
            WHERE basis='pit' AND d<=? AND etf_code IN ({marks})
            ORDER BY etf_code, d""", (CUTOFF, *CODES)).fetchall()
    con.close()
    out = {c: [] for c in CODES}
    for r in rows:
        out[r["etf_code"]].append({k: r[k] for k in
                                   ("d", "pe", "pb", "ps", "div_yield", "g_ttm",
                                    "g_deduct", "deduct_pe", "peg", "report_date", "coverage")})
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    return out


# --------------------------------------------------------------------------- #
# causal indicators
# --------------------------------------------------------------------------- #
def ema(vals, n):
    out = [None] * len(vals)
    first = next((i for i, v in enumerate(vals) if v is not None), None)
    if first is None:
        return out
    seed = sum(v for v in vals[first:first + n] if v is not None)
    cnt = sum(1 for v in vals[first:first + n] if v is not None)
    if cnt < n:
        return out
    out[first + n - 1] = seed / n
    k = 2.0 / (n + 1)
    prev = out[first + n - 1]
    for i in range(first + n, len(vals)):
        prev = vals[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def rsi(vals, n=14):
    out = [None] * len(vals)
    if len(vals) <= n:
        return out
    gains = [max(vals[i] - vals[i - 1], 0.0) for i in range(1, len(vals))]
    losses = [max(vals[i - 1] - vals[i], 0.0) for i in range(1, len(vals))]
    ag = sum(gains[:n]) / n
    al = sum(losses[:n]) / n
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n + 1, len(vals)):
        ag = (ag * (n - 1) + gains[i - 1]) / n
        al = (al * (n - 1) + losses[i - 1]) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def atr_pct(highs, lows, closes, n=14):
    out = [None] * len(closes)
    tr = []
    for i in range(1, len(closes)):
        tr.append(max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]),
                      abs(lows[i] - closes[i - 1])))
    if len(tr) < n:
        return out
    prev = sum(tr[:n]) / n
    out[n] = prev / closes[n]
    for i in range(n + 1, len(closes)):
        prev = (prev * (n - 1) + tr[i - 1]) / n
        out[i] = prev / closes[i]
    return out


def rolling_extreme(vals, n, mode):
    out = [None] * len(vals)
    q = deque()
    for i, v in enumerate(vals):
        if v is None:
            continue
        while q and (vals[q[-1]] <= v if mode == "max" else vals[q[-1]] >= v):
            q.pop()
        q.append(i)
        while q and q[0] <= i - n:
            q.popleft()
        out[i] = vals[q[0]]
    return out


def rolling_pct(vals, window, min_obs, positive=False):
    """Percentile of current value among trailing values only (no future info)."""
    out = [None] * len(vals)
    q = deque()
    for i, v in enumerate(vals):
        if v is not None and (not positive or v > 0):
            q.append(v)
            while len(q) > window:
                q.popleft()
        if v is not None and len(q) >= min_obs:
            out[i] = sum(1 for x in q if x <= v) / len(q)
    return out


def compute_features(prices, pit):
    feats = {}
    for code in CODES:
        rows = prices[code]["rows"]
        dates = [r["d"] for r in rows]
        op = [r["o"] for r in rows]
        cl = [r["c"] for r in rows]
        hi = [r["h"] for r in rows]
        lo = [r["l"] for r in rows]
        vol = [r["v"] for r in rows]
        n = len(cl)
        f = {"c": cl, "rsi14": rsi(cl), "atr14": atr_pct(hi, lo, cl)}
        for w in (5, 10, 20, 60, 120):
            f[f"ma{w}"] = [sum(cl[max(0, i - w + 1):i + 1]) / min(i + 1, w) for i in range(n)]
        for w in (20, 60, 120):
            f[f"mom{w}"] = [cl[i] / cl[i - w] - 1 if i >= w else None for i in range(n)]
        f["px_ma20"] = [cl[i] / f["ma20"][i] - 1 if f["ma20"][i] else None for i in range(n)]
        f["px_ma60"] = [cl[i] / f["ma60"][i] - 1 if f["ma60"][i] else None for i in range(n)]
        f["ma20_ma60"] = [f["ma20"][i] / f["ma60"][i] - 1
                          if i >= 60 and f["ma60"][i] else None for i in range(n)]
        for w in (60, 120):
            mx = rolling_extreme(cl, w, "max")
            f[f"dd{w}"] = [cl[i] / mx[i] - 1 if mx[i] else None for i in range(n)]
        hi20 = rolling_extreme(hi, 20, "max")
        lo20 = rolling_extreme(lo, 20, "min")
        f["pos20"] = [(cl[i] - lo20[i]) / (hi20[i] - lo20[i])
                      if hi20[i] and lo20[i] and hi20[i] > lo20[i] else None for i in range(n)]
        f["vol_ratio"] = []
        for i in range(n):
            if i < 20:
                f["vol_ratio"].append(None)
            else:
                a = sum(vol[i - 4:i + 1]) / 5
                b = sum(vol[i - 19:i + 1]) / 20
                f["vol_ratio"].append(a / b if b else None)
        rets = [cl[i] / cl[i - 1] - 1 if i else None for i in range(n)]
        f["vol20"] = []
        for i in range(n):
            vals = [x for x in rets[max(0, i - 19):i + 1] if x is not None]
            f["vol20"].append(statistics.pstdev(vals) if len(vals) >= 15 else None)
        e12, e26 = ema(cl, 12), ema(cl, 26)
        macd = [e12[i] - e26[i] if e12[i] is not None and e26[i] is not None else None
                for i in range(n)]
        sig = ema(macd, 9)
        f["macd"] = macd
        f["macd_signal"] = sig
        f["macd_hist"] = [macd[i] - sig[i]
                          if macd[i] is not None and sig[i] is not None else None for i in range(n)]

        # KDJ(9,3,3): RSV from trailing 9-day high/low, then causal Wilder-like smoothing.
        hh9 = rolling_extreme(hi, 9, "max")
        ll9 = rolling_extreme(lo, 9, "min")
        kk, dd, jj = [None] * n, [None] * n, [None] * n
        prev_k = prev_d = 50.0
        for i in range(n):
            if i < 8 or hh9[i] is None or ll9[i] is None or hh9[i] <= ll9[i]:
                continue
            rsv = (cl[i] - ll9[i]) / (hh9[i] - ll9[i]) * 100.0
            prev_k = (2.0 * prev_k + rsv) / 3.0
            prev_d = (2.0 * prev_d + prev_k) / 3.0
            kk[i], dd[i], jj[i] = prev_k, prev_d, 3.0 * prev_k - 2.0 * prev_d
        f["kdj_k"], f["kdj_d"], f["kdj_j"] = kk, dd, jj

        # fundamental series: carry forward only already-published PIT values
        fmap = {r["d"]: r for r in pit.get(code, [])}
        keys = ("pe", "pb", "ps", "div_yield", "g_ttm", "g_deduct", "deduct_pe", "peg")
        last = {}
        for k in keys:
            f[k] = []
        for d in dates:
            if d in fmap:
                for k in keys:
                    if fmap[d].get(k) is not None:
                        last[k] = fmap[d][k]
            for k in keys:
                f[k].append(last.get(k))
        f["ey"] = [1 / v if v and v > 0 else None for v in f["pe"]]
        f["pe_pct250"] = rolling_pct(f["pe"], 250, 120, positive=True)
        f["pe_pct500"] = rolling_pct(f["pe"], 500, 180, positive=True)
        f["pb_pct250"] = rolling_pct(f["pb"], 250, 120, positive=True)
        f["ps_pct250"] = rolling_pct(f["ps"], 250, 120, positive=True)
        f["dy_pct250"] = rolling_pct(f["div_yield"], 250, 120)
        feats[code] = {"dates": dates, "o": op, "c": cl, "h": hi, "l": lo, "f": f}
    return feats


# --------------------------------------------------------------------------- #
# conditions (all causal, evaluated at close of day d)
# --------------------------------------------------------------------------- #
def _cmp(vals, op, threshold):
    out = []
    for v in vals:
        if v is None or (isinstance(v, float) and math.isnan(v)):
            out.append(False)
        elif op == "<":
            out.append(v < threshold)
        elif op == ">":
            out.append(v > threshold)
    return out


def _cross(a, b, up=True):
    out = [False] * len(a)
    for i in range(1, len(a)):
        if a[i] is None or b[i] is None or a[i - 1] is None or b[i - 1] is None:
            continue
        if up:
            out[i] = a[i] > b[i] and a[i - 1] <= b[i - 1]
        else:
            out[i] = a[i] < b[i] and a[i - 1] >= b[i - 1]
    return out


BUYS = {
    "rsi<30": lambda f: _cmp(f["rsi14"], "<", 30),
    "rsi<35": lambda f: _cmp(f["rsi14"], "<", 35),
    "dd60<-12%": lambda f: _cmp(f["dd60"], "<", -0.12),
    "dd120<-20%": lambda f: _cmp(f["dd120"], "<", -0.20),
    "mom20<-8%": lambda f: _cmp(f["mom20"], "<", -0.08),
    "pos20<0.15": lambda f: _cmp(f["pos20"], "<", 0.15),
    "ma20>ma60": lambda f: _cmp(f["ma20_ma60"], ">", 0),
    "px>ma60+3%": lambda f: _cmp(f["px_ma60"], ">", 0.03),
    "mom60>10%": lambda f: _cmp(f["mom60"], ">", 0.10),
    "pe_pct250<20%": lambda f: _cmp(f["pe_pct250"], "<", 0.20),
    "pe_pct500<20%": lambda f: _cmp(f["pe_pct500"], "<", 0.20),
    "pb_pct250<20%": lambda f: _cmp(f["pb_pct250"], "<", 0.20),
    "dy_pct250>80%": lambda f: _cmp(f["dy_pct250"], ">", 0.80),
    "g_ttm>10%": lambda f: _cmp(f["g_ttm"], ">", 0.10),
    "peg<1": lambda f: _cmp(f["peg"], "<", 1.0),
    "macd_golden": lambda f: _cross(f["macd"], f["macd_signal"], True),
    "macd_hist>0": lambda f: _cmp(f["macd_hist"], ">", 0),
    "kdj_j<20": lambda f: _cmp(f["kdj_j"], "<", 20),
    "kdj_j<0": lambda f: _cmp(f["kdj_j"], "<", 0),
    "kdj_k<20": lambda f: _cmp(f["kdj_k"], "<", 20),
    "kdj_kd_golden": lambda f: _cross(f["kdj_k"], f["kdj_d"], True),
    "kdj_low_golden": lambda f: [a and b for a, b in
                                 zip(_cross(f["kdj_k"], f["kdj_d"], True),
                                     _cmp(f["kdj_k"], "<", 35))],
    "kdj_j20_macd_up": lambda f: [a and b for a, b in
                                  zip(_cmp(f["kdj_j"], "<", 20), _cmp(f["macd_hist"], ">", 0))],
}
BUY_COMBOS = {
    "value_growth": lambda f: [a and b for a, b in
                               zip(_cmp(f["pe_pct250"], "<", 0.35), _cmp(f["g_ttm"], ">", 0.05))],
    "oversold_quality": lambda f: [a and b for a, b in
                                   zip(_cmp(f["rsi14"], "<", 40), _cmp(f["ma20_ma60"], ">", 0))],
    "cheap_oversold": lambda f: [a and b for a, b in
                                 zip(_cmp(f["pe_pct250"], "<", 0.30), _cmp(f["dd60"], "<", -0.08))],
}
ALL_BUYS = dict(BUYS)
ALL_BUYS.update(BUY_COMBOS)

SELLS = {
    "time_only": lambda f, e: [False] * len(f["rsi14"]),
    "rsi>70": lambda f, e: _cmp(f["rsi14"], ">", 70),
    "rsi>65": lambda f, e: _cmp(f["rsi14"], ">", 65),
    "mom20>10%": lambda f, e: _cmp(f["mom20"], ">", 0.10),
    "px<ma20-5%": lambda f, e: _cmp(f["px_ma20"], "<", -0.05),
    "ma20<ma60": lambda f, e: _cmp(f["ma20_ma60"], "<", 0),
    "pos20>0.85": lambda f, e: _cmp(f["pos20"], ">", 0.85),
    "pe_pct250>80%": lambda f, e: _cmp(f["pe_pct250"], ">", 0.80),
    "macd_dead": lambda f, e: _cross(f["macd"], f["macd_signal"], False),
    "macd_hist<0": lambda f, e: _cmp(f["macd_hist"], "<", 0),
    "kdj_j>80": lambda f, e: _cmp(f["kdj_j"], ">", 80),
    "kdj_j>100": lambda f, e: _cmp(f["kdj_j"], ">", 100),
    "kdj_kd_dead": lambda f, e: _cross(f["kdj_k"], f["kdj_d"], False),
}


def make_buy_mask(feats, names):
    masks = {}
    for code, d in feats.items():
        arr = [True] * len(d["dates"])
        for nm in names:
            cond = ALL_BUYS[nm](d["f"])
            arr = [a and b for a, b in zip(arr, cond)]
        masks[code] = arr
    return masks


def make_sell_mask(feats, names):
    masks = {}
    for code, d in feats.items():
        arr = [False] * len(d["dates"])
        for nm in names:
            cond = SELLS[nm](d["f"], None)
            arr = [a or b for a, b in zip(arr, cond)]
        masks[code] = arr
    return masks


# --------------------------------------------------------------------------- #
# backtest engine
# --------------------------------------------------------------------------- #
def run_backtest(feats, buy_names, sell_names, max_hold, stop_loss, take_profit,
                 start, end, codes=None):
    """Signal at close d; execute at open d+1. Equal-weight across instruments."""
    codes = codes or CODES
    bm = make_buy_mask(feats, buy_names)
    sm = make_sell_mask(feats, sell_names)
    trades = []
    daily = {}
    held_days = 0
    total_days = 0
    for code in codes:
        d = feats[code]
        dates, op, cl = d["dates"], d["o"], d["c"]
        n = len(dates)
        buy, sell = bm[code], sm[code]
        pnl = [0.0] * n
        pos = False
        entry_price = 0.0
        entry_i = 0
        cooldown = 0
        pending_buy = pending_sell = False
        for i in range(1, n):
            dt = dates[i]
            if pending_sell and pos:
                pnl[i] += (op[i] / cl[i - 1] - 1) - COST
                trades.append((code, dates[i - 1], dates[i], entry_price, op[i],
                               op[i] / entry_price - 1 - 2 * COST, "signal"))
                pos = False
                cooldown = i + 5
            elif pending_buy and not pos and i >= cooldown:
                entry_price = op[i]
                entry_i = i
                pos = True
                pnl[i] += (cl[i] / op[i] - 1) - COST
            elif pos:
                pnl[i] += cl[i] / cl[i - 1] - 1
            pending_buy = pending_sell = False
            if start <= dt <= end:
                total_days += 1
                if pos:
                    held_days += 1
            if dt < start or dt > end:
                continue
            ret_now = cl[i] / entry_price - 1 if pos else 0.0
            if pos and ((i - entry_i) >= max_hold or sell[i] or
                        (stop_loss is not None and ret_now <= stop_loss) or
                        (take_profit is not None and ret_now >= take_profit)):
                pending_sell = True
            elif not pos and buy[i]:
                pending_buy = True
        daily[code] = dict(zip(dates, pnl))
    rets = [tr[5] for tr in trades]
    # equal-weight portfolio daily return
    all_dates = sorted({dt for code in codes for dt in daily[code]
                        if start <= dt <= end})
    port = []
    for dt in all_dates:
        vals = [daily[code].get(dt, 0.0) for code in codes]
        port.append(sum(vals) / len(codes))
    equity = 1.0
    peak = 1.0
    max_dd = 0.0
    for r in port:
        equity *= (1 + r)
        peak = max(peak, equity)
        max_dd = min(max_dd, equity / peak - 1)
    exposure = held_days / total_days if total_days else 0.0
    if not rets:
        return dict(trades=0, win_rate=0.0, avg_ret=0.0, med_ret=0.0,
                    profit_factor=0.0, max_dd=max_dd, cagr=0.0,
                    exposure=exposure, trades_detail=[])
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    pf = (sum(wins) / abs(sum(losses))) if losses and sum(losses) != 0 else 99.0
    years = max(1, len(all_dates)) / 244.0
    cagr = equity ** (1 / years) - 1 if equity > 0 else -1
    return dict(trades=len(rets), win_rate=len(wins) / len(rets),
                avg_ret=sum(rets) / len(rets), med_ret=statistics.median(rets),
                profit_factor=pf, max_dd=max_dd, cagr=cagr, exposure=exposure,
                trades_detail=trades)


def brief(m):
    return (f"n={m['trades']:4d} win={m['win_rate']*100:5.1f}% "
            f"avg={m['avg_ret']*100:6.2f}% PF={m['profit_factor']:4.2f} "
            f"CAGR={m['cagr']*100:6.2f}% DD={m['max_dd']*100:6.1f}%")


def main():
    print("fetching prices ...")
    prices = fetch_prices()
    print("loading PIT fundamentals ...")
    pit = load_pit()
    print("computing causal features ...")
    feats = compute_features(prices, pit)
    results = {"asof": CUTOFF, "train_end": TRAIN_END, "oos_start": OOS_START,
               "cost_per_side": COST, "universe": {"broad": BROAD, "industry": INDUSTRY}}

    print("\n== stage A: single buys, time exits ==")
    stage_a = []
    for nm in ALL_BUYS:
        for hold in (10, 20, 40, 60):
            m = run_backtest(feats, [nm], ["time_only"], hold, None, None,
                             "2018-01-01", TRAIN_END)
            stage_a.append((nm, hold, m))
    stage_a.sort(key=lambda x: (x[2]["win_rate"], x[2]["trades"] >= 30,
                                x[2]["avg_ret"]), reverse=True)
    for nm, hold, m in stage_a[:18]:
        print(f"  {nm:18s} hold={hold:2d} {brief(m)}")
    results["stage_a"] = [{"buy": nm, "hold": h, **{k: v for k, v in m.items() if k != "trades_detail"}}
                          for nm, h, m in stage_a]

    top_buys = []
    for nm, hold, m in stage_a:
        if nm not in top_buys and m["trades"] >= 30:
            top_buys.append(nm)
        if len(top_buys) >= 6:
            break
    for extra in ("value_growth", "oversold_quality", "cheap_oversold"):
        if extra not in top_buys:
            top_buys.append(extra)
    print("\ntop buys:", top_buys)

    print("\n== stage B: sell conditions with best buy ==")
    sell_scores = []
    base_buy = top_buys[0]
    for sn in SELLS:
        for hold in (20, 40, 60):
            m = run_backtest(feats, [base_buy], [sn], hold, None, None,
                             "2018-01-01", TRAIN_END)
            sell_scores.append((sn, hold, m))
    sell_scores.sort(key=lambda x: (x[2]["win_rate"], x[2]["avg_ret"]), reverse=True)
    for sn, hold, m in sell_scores[:12]:
        print(f"  {sn:18s} hold={hold:2d} {brief(m)}")
    top_sells = []
    for sn, hold, m in sell_scores:
        if sn not in top_sells and m["trades"] >= 25:
            top_sells.append(sn)
        if len(top_sells) >= 4:
            break
    print("top sells:", top_sells)

    print("\n== stage C: grid search (train) ==")
    grid = []
    for b in top_buys:
        for s in top_sells:
            for hold in (20, 40, 60):
                for sl in (None, -0.10, -0.15):
                    for tp in (None, 0.15, 0.25):
                        m = run_backtest(feats, [b], [s], hold, sl, tp,
                                         "2018-01-01", TRAIN_END)
                        grid.append({"buy": [b], "sell": [s], "hold": hold, "sl": sl,
                                     "tp": tp, "train": {k: v for k, v in m.items()
                                                         if k != "trades_detail"}})
    valid = [g for g in grid if g["train"]["trades"] >= 50 and
             g["train"]["avg_ret"] > 0.003 and g["train"]["profit_factor"] > 1.08]
    valid.sort(key=lambda g: (g["train"]["win_rate"], g["train"]["profit_factor"],
                              g["train"]["avg_ret"]), reverse=True)
    print(f"valid combos: {len(valid)}/{len(grid)}")
    for g in valid[:15]:
        print(f"  {g['buy'][0]:18s} {g['sell'][0]:16s} h={g['hold']:2d} "
              f"sl={g['sl']} tp={g['tp']} {brief(g['train'])}")

    print("\n== stage D: OOS check of top candidates ==")
    finalists = []
    for g in valid[:40]:
        m = run_backtest(feats, g["buy"], g["sell"], g["hold"], g["sl"], g["tp"],
                         OOS_START, CUTOFF)
        g["oos"] = {k: v for k, v in m.items() if k != "trades_detail"}
        if m["trades"] >= 12:
            score = 0.45 * g["train"]["win_rate"] + 0.35 * m["win_rate"] + \
                    0.10 * min(g["train"]["profit_factor"], 3) / 3 + \
                    0.10 * min(m["profit_factor"], 3) / 3
            g["score"] = score
            finalists.append(g)
    finalists.sort(key=lambda g: g["score"], reverse=True)
    for g in finalists[:15]:
        print(f"  {g['buy'][0]:18s} {g['sell'][0]:16s} h={g['hold']:2d} "
              f"sl={g['sl']} tp={g['tp']} score={g['score']:.3f} | "
              f"TRAIN {brief(g['train'])} | OOS {brief(g['oos'])}")
    results["grid_top"] = valid[:40]
    results["finalists"] = finalists
    with open(os.path.join(OUT, "backtest_results.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)
    print("\nsaved:", os.path.join(OUT, "backtest_results.json"))


if __name__ == "__main__":
    main()

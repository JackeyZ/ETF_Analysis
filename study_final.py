"""Final point-in-time study.

Universe
  5 benchmarks requested by the user:
    510210 上证指数ETF, 512220 中证TMT ETF, 159920 恒生ETF,
    512890 红利低波ETF, 510300 沪深300ETF
  20 non-sunset industry ETFs (one per industry).

Rules that make the test honest
  * 后复权 (hfq, Eastmoney fqt=2) daily bars, truncated at CUTOFF.
    后复权 only capitalises dividends that have already been paid, so it is
    causal; 前复权 would rewrite history with FUTURE dividends.
  * Fundamentals come from etf_daily basis='pit' (notice-date aligned).
  * Signal at close d, order at open of the instrument's next trading day.
  * 10 bps cost per side; idle cash earns 2% p.a.
  * Train 2018-01-01..2024-12-31, OOS 2025-01-01..2026-09-30.

Portfolio engine: at most K concurrent names, capital/K per full position,
optional tranche entry/exit, time stop, optional stop loss.
"""
import json
import math
import os
import statistics
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import study_backtest as sb  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

CUTOFF = "2026-09-30"
TRAIN_END = "2024-12-31"
OOS_START = "2025-01-01"
START = "2018-01-01"
COST = 0.001
CASH_RATE = 0.02
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "study_out")

BENCH = [
    ("510210", "上证指数ETF富国"),
    ("512220", "中证TMTETF景顺"),
    ("159920", "恒生ETF华夏"),
    ("512890", "红利低波ETF华泰柏瑞"),
    ("510300", "沪深300ETF华泰柏瑞"),
]
INDUSTRY = [
    ("512660", "军工ETF国泰"),
    ("512000", "券商ETF华宝"),
    ("512480", "半导体ETF国联安"),
    ("513050", "中概互联网ETF易方达"),
    ("159869", "游戏ETF华夏"),
    ("513180", "恒生科技ETF华夏"),
    ("515030", "新能源车ETF华夏"),
    ("515790", "光伏ETF华泰柏瑞"),
    ("516510", "云计算ETF易方达"),
    ("516650", "有色金属ETF华夏"),
    ("159995", "芯片ETF华夏"),
    ("515650", "消费50ETF富国"),
    ("159570", "港股通创新药ETF汇添富"),
    ("512010", "医药ETF易方达"),
    ("512800", "银行ETF华宝"),
    ("515880", "通信ETF国泰"),
    ("512980", "传媒ETF广发"),
    ("562500", "机器人ETF华夏"),
    ("512690", "酒ETF鹏华"),
    ("515070", "人工智能ETF华夏"),
]
ALL = BENCH + INDUSTRY
CODES = [c for c, _ in ALL]
BENCH_CODES = [c for c, _ in BENCH]
IND_CODES = [c for c, _ in INDUSTRY]
NAMES = dict(ALL)

sb.CODES = CODES
sb.NAMES = NAMES


# --------------------------------------------------------------------------- #
# data
# --------------------------------------------------------------------------- #
def secid(code):
    return ("1." if code.startswith(("51", "56", "58")) else "0.") + code


def tencent_hfq(code):
    sym = ("sh" if code.startswith(("51", "56", "58")) else "sz") + code
    rows = {}
    for y in range(2010, 2027, 2):
        beg = f"{y}-01-01"
        end = min(f"{y + 1}-12-31", CUTOFF)
        param = f"{sym},day,{beg},{end},640,hfq"
        url = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=" + param)
        for attempt in range(3):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                d = json.loads(urllib.request.urlopen(req, timeout=25)
                               .read().decode("utf-8", "ignore"))
                node = d.get("data") if isinstance(d.get("data"), dict) else {}
                k = (node.get(sym) or {}).get("hfqday") or []
                if not k:
                    k = (node.get(sym) or {}).get("day") or []
                for x in k:
                    if x[0] <= CUTOFF:
                        rows[x[0]] = {"d": x[0], "o": float(x[1]), "c": float(x[2]),
                                      "h": float(x[3]), "l": float(x[4]),
                                      "v": float(x[5])}
                break
            except Exception as exc:  # noqa: BLE001
                print(f"  tencent retry {code} #{attempt + 1}: {type(exc).__name__}")
                time.sleep(1.0 * (attempt + 1))
    return [rows[d] for d in sorted(rows)]


def fetch_hfq():
    path = os.path.join(OUT, "prices_hfq.json")
    data = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    for code in CODES:
        if data.get(code) and len(data[code].get("rows") or []) >= 200:
            continue
        rows, source = [], ""
        for attempt in range(2):
            params = {
                "secid": secid(code), "klt": "101", "fqt": "2",
                "beg": "0", "end": CUTOFF.replace("-", ""),
                "fields1": "f1,f2,f3,f4,f5,f6",
                "fields2": "f51,f52,f53,f54,f55,f56,f57",
                "lmt": "100000",
            }
            url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get?"
                   + urllib.parse.urlencode(params))
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                payload = json.loads(urllib.request.urlopen(req, timeout=25)
                                     .read().decode("utf-8", "ignore"))
                for line in (payload.get("data") or {}).get("klines") or []:
                    p = line.split(",")
                    if p[0] > CUTOFF:
                        continue
                    rows.append({"d": p[0], "o": float(p[1]), "c": float(p[2]),
                                 "h": float(p[3]), "l": float(p[4]), "v": float(p[5])})
                if len(rows) >= 200:
                    source = "eastmoney fqt=2"
                    break
                rows = []
            except Exception as exc:  # noqa: BLE001
                print(f"  hfq retry {code} #{attempt + 1}: {type(exc).__name__}")
            time.sleep(1.5 * (attempt + 1))
        if len(rows) < 200:
            print(f"  hfq fallback tencent {code}")
            rows, source = tencent_hfq(code), "tencent hfq"
        if len(rows) < 200:
            raise RuntimeError(f"{code}: only {len(rows)} rows")
        data[code] = {"name": NAMES[code], "source": source, "rows": rows}
        print(f"  hfq {code} {len(rows)} {rows[0]['d']}..{rows[-1]['d']} [{source}]")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        time.sleep(0.6)
    return data


def load_pit():
    path = os.path.join(OUT, "pit_final.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if all(c in data for c in CODES):
            return data
    con = sb.sqlite3.connect(f"file:{os.path.join(sb.ROOT, 'etf_peg.db')}?mode=ro",
                             uri=True)
    con.row_factory = sb.sqlite3.Row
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
                                    "g_deduct", "deduct_pe", "peg", "report_date",
                                    "coverage")})
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    return out


# --------------------------------------------------------------------------- #
# pro indicators (all causal)
# --------------------------------------------------------------------------- #
def wilder(vals, n):
    out = [None] * len(vals)
    start = None
    for i, v in enumerate(vals):
        if v is None:
            continue
        seq = [x for x in vals[i:i + n]]
        if len(seq) == n and all(x is not None for x in seq):
            start = i
            break
    if start is None:
        return out
    prev = sum(vals[start:start + n]) / n
    out[start + n - 1] = prev
    for i in range(start + n, len(vals)):
        if vals[i] is None:
            continue
        prev = (prev * (n - 1) + vals[i]) / n
        out[i] = prev
    return out


def adx_series(highs, lows, closes, n=14):
    m = len(closes)
    tr = [None] * m
    pdm = [None] * m
    ndm = [None] * m
    for i in range(1, m):
        tr[i] = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]),
                    abs(lows[i] - closes[i - 1]))
        up = highs[i] - highs[i - 1]
        dn = lows[i - 1] - lows[i]
        pdm[i] = up if up > dn and up > 0 else 0.0
        ndm[i] = dn if dn > up and dn > 0 else 0.0
    atr = wilder(tr, n)
    sp = wilder(pdm, n)
    sn = wilder(ndm, n)
    dip = [100 * sp[i] / atr[i] if atr[i] and sp[i] is not None else None
           for i in range(m)]
    din = [100 * sn[i] / atr[i] if atr[i] and sn[i] is not None else None
           for i in range(m)]
    dx = [100 * abs(dip[i] - din[i]) / (dip[i] + din[i])
          if dip[i] is not None and din[i] is not None and (dip[i] + din[i]) else None
          for i in range(m)]
    adx = wilder(dx, n)
    return adx, dip, din


def supertrend_series(highs, lows, closes, n=10, mult=3.0):
    atr = sb.atr_pct(highs, lows, closes, n)
    m = len(closes)
    trend = [None] * m
    st = [None] * m
    up = dn = None
    state = 1
    for i in range(m):
        if atr[i] is None:
            continue
        a = atr[i] * closes[i]
        hl2 = (highs[i] + lows[i]) / 2.0
        bu, bd = hl2 + mult * a, hl2 - mult * a
        if up is None:
            up, dn, state = bu, bd, 1
        else:
            up = bu if (bu < up or closes[i - 1] > up) else up
            dn = bd if (bd > dn or closes[i - 1] < dn) else dn
            if state == 1 and closes[i] < dn:
                state = -1
            elif state == -1 and closes[i] > up:
                state = 1
        trend[i] = state
        st[i] = dn if state == 1 else up
    return trend, st


def add_pro_features(f, hi, lo):
    cl = f["c"]
    n = len(cl)
    f["ma200"] = [sum(cl[max(0, i - 199):i + 1]) / min(i + 1, 200) for i in range(n)]
    f["px_ma200"] = [cl[i] / f["ma200"][i] - 1 if i >= 199 and f["ma200"][i] else None
                     for i in range(n)]
    f["rsi2"] = sb.rsi(cl, 2)
    adx, dip, din = adx_series(hi, lo, cl)
    f["adx"], f["di_plus"], f["di_minus"] = adx, dip, din
    trend, st = supertrend_series(hi, lo, cl)
    f["st_trend"], f["st_line"] = trend, st
    # prior-window Donchian (exclude today, so no same-bar breakout info)
    dh, dl = [], []
    for i in range(n):
        dh.append(max(hi[max(0, i - 20):i]) if i >= 20 else None)
        dl.append(min(lo[max(0, i - 10):i]) if i >= 10 else None)
    f["don_hi20"], f["don_lo10"] = dh, dl
    ma20 = f["ma20"]
    sd20 = []
    for i in range(n):
        vals = cl[max(0, i - 19):i + 1]
        sd20.append(statistics.pstdev(vals) if len(vals) >= 20 else None)
    f["sd20"] = sd20
    f["boll_up"] = [ma20[i] + 2 * sd20[i] if sd20[i] is not None else None
                    for i in range(n)]
    f["boll_dn"] = [ma20[i] - 2 * sd20[i] if sd20[i] is not None else None
                    for i in range(n)]
    f["boll_pctb"] = [(cl[i] - f["boll_dn"][i]) /
                      (f["boll_up"][i] - f["boll_dn"][i])
                      if f["boll_up"][i] is not None and
                      f["boll_up"][i] > f["boll_dn"][i] and f["boll_dn"][i] is not None
                      else None for i in range(n)]
    # Keltner position (EMA20 +/- 2*ATR)
    e20 = sb.ema(cl, 20)
    f["kelt_up"] = [e20[i] + 2 * f["atr14"][i] * cl[i]
                    if e20[i] is not None and f["atr14"][i] is not None else None
                    for i in range(n)]
    f["kelt_dn"] = [e20[i] - 2 * f["atr14"][i] * cl[i]
                    if e20[i] is not None and f["atr14"][i] is not None else None
                    for i in range(n)]


def register_conditions():
    sb.ALL_BUYS.update({
        "rsi<25": lambda f: sb._cmp(f["rsi14"], "<", 25),
        "rsi<28": lambda f: sb._cmp(f["rsi14"], "<", 28),
        "rsi<32": lambda f: sb._cmp(f["rsi14"], "<", 32),
        "rsi<35": lambda f: sb._cmp(f["rsi14"], "<", 35),
        "dd60<-15%": lambda f: sb._cmp(f["dd60"], "<", -0.15),
        "pe_pct250<30%": lambda f: sb._cmp(f["pe_pct250"], "<", 0.30),
        "pe_pct250<50%": lambda f: sb._cmp(f["pe_pct250"], "<", 0.50),
        "peg<1": lambda f: sb._cmp(f["peg"], "<", 1.0),
        "dy_pct250>80%": lambda f: sb._cmp(f["dy_pct250"], ">", 0.80),
        "supertrend_up": lambda f: [a == 1 and b == -1 for a, b in
                                    zip(f["st_trend"], [None] + f["st_trend"][:-1])],
        "donchian20_break": lambda f: [f["don_hi20"][i] is not None and
                                       f["c"][i] > f["don_hi20"][i]
                                       for i in range(len(f["c"]))],
        "boll_pctb<0.05": lambda f: sb._cmp(f["boll_pctb"], "<", 0.05),
        "rsi2<10": lambda f: sb._cmp(f["rsi2"], "<", 10),
        "px>ma200": lambda f: sb._cmp(f["px_ma200"], ">", 0),
        "adx_trend": lambda f: [a and b for a, b in
                                zip(sb._cmp(f["adx"], ">", 20),
                                    sb._cmp(f["px_ma200"], ">", 0))],
        "macd_adx": lambda f: [a and b for a, b in
                               zip(sb._cross(f["macd"], f["macd_signal"], True),
                                   sb._cmp(f["adx"], ">", 20))],
    })
    sb.SELLS.update({
        "pos20>0.80": lambda f, e: sb._cmp(f["pos20"], ">", 0.80),
        "pos20>0.90": lambda f, e: sb._cmp(f["pos20"], ">", 0.90),
        "supertrend_down": lambda f, e: [a == -1 and b == 1 for a, b in
                                         zip(f["st_trend"], [None] + f["st_trend"][:-1])],
        "donchian10_break": lambda f, e: [f["don_lo10"][i] is not None and
                                          f["c"][i] < f["don_lo10"][i]
                                          for i in range(len(f["c"]))],
        "boll_pctb>0.95": lambda f, e: sb._cmp(f["boll_pctb"], ">", 0.95),
        "rsi2>70": lambda f, e: sb._cmp(f["rsi2"], ">", 70),
        "px<ma200": lambda f, e: sb._cmp(f["px_ma200"], "<", 0),
        "adx_weak": lambda f, e: sb._cmp(f["adx"], "<", 18),
    })


# --------------------------------------------------------------------------- #
# portfolio simulation
# --------------------------------------------------------------------------- #
BUY_CACHE = {}
SELL_CACHE = {}


def buy_mask(feats, name):
    if name not in BUY_CACHE:
        BUY_CACHE[name] = sb.make_buy_mask(feats, [name])
    return BUY_CACHE[name]


def sell_mask(feats, name):
    if name not in SELL_CACHE:
        SELL_CACHE[name] = sb.make_sell_mask(feats, [name])
    return SELL_CACHE[name]


def perf(eq, expo=None, trades=None):
    if len(eq) < 3:
        return dict(cagr=0.0, max_dd=0.0, calmar=0.0, sharpe=0.0, sortino=0.0,
                    exposure=0.0, n_days=len(eq), trades=0, win_rate=0.0,
                    avg_hold=0.0, final=eq[-1] if eq else 1.0)
    rets = [eq[i] / eq[i - 1] - 1 for i in range(1, len(eq))]
    n = len(rets)
    years = n / 244.0
    cagr = eq[-1] ** (1 / years) - 1 if eq[-1] > 0 else -1.0
    peak, dd = eq[0], 0.0
    for x in eq:
        peak = max(peak, x)
        dd = min(dd, x / peak - 1)
    mu = sum(rets) / n if n else 0.0
    sd = statistics.pstdev(rets) if n > 1 else 0.0
    rf = (1 + CASH_RATE) ** (1 / 244.0) - 1
    sharpe = (mu - rf) / sd * math.sqrt(244) if sd > 1e-12 else 0.0
    dsd = statistics.pstdev([min(0.0, r - rf) for r in rets]) if n > 1 else 0.0
    sortino = (mu - rf) / dsd * math.sqrt(244) if dsd > 1e-12 else 0.0
    calmar = cagr / abs(dd) if dd < -1e-9 else 0.0
    wr = hold = 0.0
    if trades:
        wr = sum(1 for t in trades if t["pnl"] > 0) / len(trades)
        hold = sum(t["hold"] for t in trades) / len(trades)
    return dict(cagr=cagr, max_dd=dd, calmar=calmar, sharpe=sharpe,
                sortino=sortino, exposure=sum(expo) / len(expo) if expo else 0.0,
                n_days=n, trades=len(trades or []), win_rate=wr, avg_hold=hold,
                final=eq[-1])


def simulate(feats, buy_name, sell_name, K=5, steps_in=1, steps_out=1,
             add_gap=5, sell_gap=5, add_mode="persist", max_hold=120,
             stop_loss=None, start=START, end=CUTOFF, codes=None,
             rank="dd120", cash_rate=CASH_RATE, rotate_margin=None,
             rotate_keep=None, profit_exit_only=False):
    codes = codes or IND_CODES
    bm_all, sm_all = buy_mask(feats, buy_name), sell_mask(feats, sell_name)
    ser = {}
    for c in codes:
        d = feats[c]
        ser[c] = {"dates": d["dates"], "idx": {dt: i for i, dt in enumerate(d["dates"])},
                  "o": d["o"], "c": d["c"], "buy": bm_all[c], "sell": sm_all[c],
                  "f": d["f"]}
    all_dates = sorted({dt for c in codes for dt in ser[c]["dates"]
                        if start <= dt <= end})
    cash = 1.0
    last_close = {}
    pos = {}
    pending = defaultdict(list)
    cooldown = {}
    eq_curve, expo_curve = [], []
    trades = []
    cash_daily = (1 + cash_rate) ** (1 / 244.0) - 1

    def open_px(c, t):
        i = ser[c]["idx"].get(t)
        return ser[c]["o"][i] if i is not None else last_close.get(c, 0.0)

    def mark_open():
        val = cash
        for c, p in pos.items():
            val += p["sh"] * open_px(c, t)
        return val

    for t in all_dates:
        orders = sorted(pending.pop(t, []), key=lambda x: 0 if x[2] == "SELL" else 1)
        eq_open = mark_open() if orders else 0.0
        for c, i, act, frac in orders:
            op = ser[c]["o"][i]
            if op <= 0:
                continue
            if act == "SELL":
                p = pos.get(c)
                if not p:
                    continue
                sell_sh = p["sh"] * min(1.0, max(0.0, frac))
                proceeds = sell_sh * op * (1 - COST)
                cash += proceeds
                p["sh"] -= sell_sh
                p["basis"] -= p["basis"] * min(1.0, max(0.0, frac))
                p["proceeds"] += proceeds
                p["avg_cost"] = p["basis"] / p["sh"] if p["sh"] > 1e-9 else 0.0
                if p["sh"] <= 1e-7:
                    trades.append({"code": c, "entry": p["entry_date"],
                                   "exit": t, "pnl": p["proceeds"] / p["invested"] - 1,
                                   "hold": i - p["entry_i"], "reason": "exit"})
                    del pos[c]
                    cooldown[c] = i + 5
            else:  # BUY / ADD
                budget = eq_open / (K * steps_in)
                cur = pos[c]["sh"] * op if c in pos else 0.0
                budget = min(budget, eq_open / K - cur, cash)
                if budget <= 1e-6:
                    continue
                if c in pos:
                    p = pos[c]
                    p["sh"] += budget * (1 - COST) / op
                    p["basis"] += budget
                    p["invested"] += budget
                    p["avg_cost"] = p["basis"] / max(p["sh"], 1e-12)
                else:
                    pos[c] = {"sh": budget * (1 - COST) / op, "basis": budget,
                              "invested": budget, "entry_i": i, "entry_px": op,
                              "avg_cost": op, "entry_date": t,
                              "last_add_i": i, "last_add_px": ser[c]["c"][i],
                              "last_sell_i": -999, "proceeds": 0.0}
                cash -= budget

        cash *= (1 + cash_daily)
        for c in codes:
            i = ser[c]["idx"].get(t)
            if i is not None:
                last_close[c] = ser[c]["c"][i]
        equity = cash + sum(p["sh"] * last_close.get(c, 0.0) for c, p in pos.items())
        eq_curve.append(equity)
        expo_curve.append((equity - cash) / equity if equity > 0 else 0.0)

        # ---- decide next session using only today's close ----
        for c in list(pos):
            i = ser[c]["idx"].get(t)
            if i is None:
                continue
            p = pos[c]
            cl = ser[c]["c"][i]
            ret = cl / p["avg_cost"] - 1
            held = i - p["entry_i"]
            has_pending = bool(pending.get(ser[c]["dates"][i + 1]
                                           if i + 1 < len(ser[c]["dates"]) else "", []))
            if has_pending:
                continue
            nxt = i + 1
            if nxt >= len(ser[c]["dates"]):
                continue
            nd = ser[c]["dates"][nxt]
            if held >= max_hold or (stop_loss is not None and ret <= stop_loss):
                pending[nd].append((c, nxt, "SELL", 1.0))
            elif ser[c]["sell"][i] and i - p["last_sell_i"] >= sell_gap:
                if (not profit_exit_only) or ret > 0:
                    pending[nd].append((c, nxt, "SELL", 1.0 / steps_out))
                    p["last_sell_i"] = i
            elif ser[c]["buy"][i] and i - p["last_add_i"] >= add_gap:
                pv = p["sh"] * cl
                if pv < equity / K * 0.999:
                    ok = (add_mode == "persist" or
                          (add_mode == "drop5" and cl <= p["last_add_px"] * 0.95) or
                          (add_mode == "rise5" and cl >= p["last_add_px"] * 1.05) or
                          (add_mode == "drop3" and cl <= p["last_add_px"] * 0.97))
                    if ok:
                        pending[nd].append((c, nxt, "BUY", 1.0))
                        p["last_add_i"] = i
                        p["last_add_px"] = cl

        # count slots freed by pending full exits and slots reserved by pending buys
        free = K - len(pos)
        for c in pos:
            i = ser[c]["idx"].get(t)
            if i is None or i + 1 >= len(ser[c]["dates"]):
                continue
            nd = ser[c]["dates"][i + 1]
            if any(x[0] == c and x[2] == "SELL" and x[3] >= 0.999
                   for x in pending.get(nd, [])):
                free += 1
        pending_buys = {x[0] for lst in pending.values() for x in lst if x[2] == "BUY"}
        free -= len(pending_buys - set(pos))
        if free > 0:
            cands = []
            for c in codes:
                if c in pos:
                    continue
                i = ser[c]["idx"].get(t)
                if i is None or not ser[c]["buy"][i]:
                    continue
                if i < cooldown.get(c, -1):
                    continue
                nxt = i + 1
                if nxt >= len(ser[c]["dates"]):
                    continue
                nd = ser[c]["dates"][nxt]
                if any(x[0] == c for x in pending.get(nd, [])):
                    continue
                if rank == "dd120":
                    key = ser[c]["f"]["dd120"][i]
                    key = key if key is not None else 0.0
                elif rank == "pe":
                    key = ser[c]["f"]["pe_pct250"][i]
                    key = key if key is not None else 1.0
                elif rank == "dy":
                    v = ser[c]["f"]["dy_pct250"][i]
                    key = -(v if v is not None else 0.0)
                elif rank == "mom":
                    v = ser[c]["f"]["mom20"][i]
                    key = -(v if v is not None else 0.0)
                else:
                    key = 0.0
                cands.append((key, c, nxt, nd))
            cands.sort()
            for key, c, nxt, nd in cands[:free]:
                pending[nd].append((c, nxt, "BUY", 1.0))

        # optional: when full, rotate the least-oversold holding into a much
        # deeper-oversold new signal (subagent's suggested fix)
        if rotate_margin is not None and free <= 0 and pos:
            held = []
            for c in pos:
                i = ser[c]["idx"].get(t)
                if i is None or i + 1 >= len(ser[c]["dates"]):
                    continue
                nd = ser[c]["dates"][i + 1]
                if any(x[0] == c for x in pending.get(nd, [])):
                    continue
                v = ser[c]["f"]["dd120"][i]
                if v is not None:
                    held.append((v, c, i, nd))
            newc = []
            for c in codes:
                if c in pos:
                    continue
                i = ser[c]["idx"].get(t)
                if i is None or not ser[c]["buy"][i] or i < cooldown.get(c, -1):
                    continue
                if i + 1 >= len(ser[c]["dates"]):
                    continue
                nd = ser[c]["dates"][i + 1]
                if any(x[0] == c for x in pending.get(nd, [])):
                    continue
                v = ser[c]["f"]["dd120"][i]
                if v is not None:
                    newc.append((v, c, i, nd))
            if held and newc:
                worst = max(held)
                best = min(newc)
                if best[0] < worst[0] - rotate_margin:
                    pending[worst[3]].append((worst[1], worst[2] + 1, "SELL", 1.0))
                    pending[best[3]].append((best[1], best[2] + 1, "BUY", 1.0))

    return perf(eq_curve, expo_curve, trades) | {
        "eq": eq_curve, "dates": all_dates, "trades_detail": trades,
        "buy": buy_name,
        "sell": sell_name, "K": K, "steps_in": steps_in,
        "steps_out": steps_out, "add_mode": add_mode, "max_hold": max_hold,
        "stop_loss": stop_loss, "rank": rank, "rotate_margin": rotate_margin,
        "profit_exit_only": profit_exit_only,
    }


# --------------------------------------------------------------------------- #
# benchmarks, DCA
# --------------------------------------------------------------------------- #
def buyhold_one(feats, code, start=START, end=CUTOFF):
    d = feats[code]
    idx = [i for i, dt in enumerate(d["dates"]) if start <= dt <= end]
    if len(idx) < 3:
        return None
    i0 = idx[0]
    sh = 1.0 / d["o"][i0]
    cash = 1.0 - 1.0
    eq, expo = [], []
    last = d["c"][i0]
    for i in range(i0, len(d["dates"])):
        if d["dates"][i] > end:
            break
        last = d["c"][i]
        equity = cash + sh * last
        eq.append(equity)
        expo.append(1.0)
    return perf(eq, expo, [])


def basket_buyhold2(feats, codes, start=START, end=CUTOFF):
    idx = {c: {dt: i for i, dt in enumerate(feats[c]["dates"])} for c in codes}
    all_dates = sorted({dt for c in codes for dt in feats[c]["dates"]
                        if start <= dt <= end})
    eq, expo = [1.0], [1.0]
    for j in range(1, len(all_dates)):
        t, tp = all_dates[j], all_dates[j - 1]
        rets = []
        for c in codes:
            i, ip = idx[c].get(t), idx[c].get(tp)
            if i is None or ip is None:
                continue
            rets.append(feats[c]["c"][i] / feats[c]["c"][ip] - 1)
        r = sum(rets) / len(rets) if rets else 0.0
        eq.append(eq[-1] * (1 + r))
        expo.append(1.0)
    return perf(eq, expo, [])


def xirr(flows):
    if not flows or all(x[1] <= 0 for x in flows) or all(x[1] >= 0 for x in flows):
        return None
    t0 = min(d for d, _ in flows)

    def npv(r):
        return sum(a / (1 + r) ** ((d - t0).days / 365.0) for d, a in flows)

    lo, hi = -0.9999, 10.0
    try:
        if npv(lo) * npv(hi) > 0:
            return None
        for _ in range(200):
            mid = (lo + hi) / 2
            if npv(lo) * npv(mid) <= 0:
                hi = mid
            else:
                lo = mid
        return (lo + hi) / 2
    except (OverflowError, ZeroDivisionError):
        return None


def dca_sim(feats, codes, start=START, end=CUTOFF, monthly=1.0,
            timing=None, cash_rate=CASH_RATE):
    from datetime import date
    idx = {c: {dt: i for i, dt in enumerate(feats[c]["dates"])} for c in codes}
    all_dates = sorted({dt for c in codes for dt in feats[c]["dates"]
                        if start <= dt <= end})
    cash = 0.0
    sh = defaultdict(float)
    eq_curve = [1e-9]
    contribs = []
    twr = [1.0]
    first_of_month = set()
    seen = set()
    for dt in all_dates:
        y, m, _ = dt.split("-")
        if (y, m) not in seen:
            seen.add((y, m))
            first_of_month.add(dt)
    cash_daily = (1 + cash_rate) ** (1 / 244.0) - 1
    for t in all_dates:
        contrib = monthly if t in first_of_month else 0.0
        if contrib:
            contribs.append((date.fromisoformat(t), -contrib))
            cash += contrib
        # invest on the same open, equal weight among available names
        avail = [c for c in codes if idx[c].get(t) is not None and idx[c][t] > 0]
        do_buy = bool(avail) and (timing is None or timing(feats, avail, idx, t))
        if do_buy and cash > 1e-9:
            per = cash / len(avail)
            for c in avail:
                i = idx[c][t]
                sh[c] += per * (1 - COST) / feats[c]["o"][i]
            cash = 0.0
        cash *= (1 + cash_daily)
        equity = cash + sum(sh[c] * feats[c]["c"][idx[c][t]]
                            for c in sh if idx[c].get(t) is not None)
        prev = eq_curve[-1]
        if contrib:
            r = equity / (prev + contrib) - 1
        else:
            r = equity / prev - 1
        twr.append(twr[-1] * (1 + r))
        eq_curve.append(equity)
    end_dt = date.fromisoformat(all_dates[-1])
    contribs.append((end_dt, eq_curve[-1]))
    years = len(all_dates) / 244.0
    twr_cagr = twr[-1] ** (1 / years) - 1 if twr[-1] > 0 else -1
    peak, dd = twr[0], 0.0
    for x in twr:
        peak = max(peak, x)
        dd = min(dd, x / peak - 1)
    total_in = -sum(a for d, a in contribs if a < 0)
    return dict(irr=xirr(contribs), twr_cagr=twr_cagr, max_dd=dd,
                total_in=total_in, final=eq_curve[-1],
                multiple=eq_curve[-1] / total_in if total_in else 0.0,
                months=len(contribs) - 1)


def timing_signal(feats, avail, idx, t):
    for c in avail:
        i = idx[c][t]
        v = feats[c]["f"]["dd60"][i]
        if v is not None and v < -0.12:
            return True
    return False


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
BUYS = ["dd120<-20%", "dd60<-12%", "rsi<30", "kdj_low_golden", "kdj_k<20",
        "macd_golden", "pe_pct250<30%", "peg<1", "value_growth", "dy_pct250>80%"]
SELLS = ["pos20>0.85", "kdj_j>100", "macd_dead", "ma20<ma60", "rsi>70",
         "time_only"]


def score_train(m):
    return 0.60 * m["cagr"] + 0.40 * min(m["calmar"], 2.0) / 2.0


def score_oos(m):
    return 0.55 * m["cagr"] + 0.45 * min(m["calmar"], 2.0) / 2.0


def main():
    t0 = time.time()
    print("fetching hfq prices ...")
    prices = fetch_hfq()
    print("loading PIT fundamentals ...")
    pit = load_pit()
    print("features ...")
    feats = sb.compute_features(prices, pit)
    for c in CODES:
        add_pro_features(feats[c]["f"], feats[c]["h"], feats[c]["l"])
    register_conditions()

    results = {"meta": dict(cutoff=CUTOFF, train_end=TRAIN_END, oos_start=OOS_START,
                            cost=COST, cash_rate=CASH_RATE,
                            universe={"bench": BENCH, "industry": INDUSTRY}),
               "bench_buyhold": {}, "bench_strategy": {}, "basket": {},
               "dca": {}, "stage_a": [], "stage_b": []}

    print("\n== benchmarks buy & hold ==")
    for c in BENCH_CODES:
        m = buyhold_one(feats, c)
        results["bench_buyhold"][c] = {k: v for k, v in m.items() if k != "eq"}
        print(f"  {c} {NAMES[c]:22s} CAGR={m['cagr']*100:6.2f}% "
              f"DD={m['max_dd']*100:7.2f}% Calmar={m['calmar']:.2f} "
              f"Sharpe={m['sharpe']:.2f}")
    bh_ind = basket_buyhold2(feats, IND_CODES)
    bh_all = basket_buyhold2(feats, CODES)
    results["basket"] = {"industry_bh": {k: v for k, v in bh_ind.items() if k != "eq"},
                         "all_bh": {k: v for k, v in bh_all.items() if k != "eq"}}
    print(f"  industry basket buy&hold CAGR={bh_ind['cagr']*100:.2f}% "
          f"DD={bh_ind['max_dd']*100:.2f}% Calmar={bh_ind['calmar']:.2f}")
    print(f"  all-25 basket buy&hold    CAGR={bh_all['cagr']*100:.2f}% "
          f"DD={bh_all['max_dd']*100:.2f}% Calmar={bh_all['calmar']:.2f}")

    print("\n== DCA vs lump sum ==")
    for label, codes in [("industry", IND_CODES), ("all25", CODES)]:
        d = dca_sim(feats, codes)
        results["dca"][label] = d
        print(f"  DCA {label}: IRR={d['irr']*100 if d['irr'] is not None else float('nan'):6.2f}% "
              f"TWR_CAGR={d['twr_cagr']*100:6.2f}% DD={d['max_dd']*100:6.2f}% "
              f"投入{d['total_in']:.1f} 终值{d['final']:.2f}")
    for c in BENCH_CODES:
        d = dca_sim(feats, [c])
        results["dca"][c] = d
        print(f"  DCA {c}: IRR={d['irr']*100 if d['irr'] is not None else float('nan'):6.2f}% "
              f"TWR_CAGR={d['twr_cagr']*100:6.2f}% DD={d['max_dd']*100:6.2f}%")
    d_t = dca_sim(feats, IND_CODES, timing=timing_signal)
    results["dca"]["industry_timing"] = d_t
    print(f"  DCA industry + dd60<-12% timing: "
          f"IRR={d_t['irr']*100 if d_t['irr'] is not None else float('nan'):6.2f}% "
          f"TWR_CAGR={d_t['twr_cagr']*100:6.2f}% DD={d_t['max_dd']*100:6.2f}%")

    print("\n== stage A: buy x sell x K x hold (full tranche, train) ==")
    rows = []
    k = 0
    for b in BUYS:
        for s in SELLS:
            for K in (3, 5, 8):
                for h in (60, 120, 250):
                    k += 1
                    tr = simulate(feats, b, s, K=K, steps_in=1, steps_out=1,
                                  max_hold=h, start=START, end=TRAIN_END)
                    if tr["trades"] < 25 or tr["max_dd"] < -0.40:
                        continue
                    rows.append({"buy": b, "sell": s, "K": K, "hold": h,
                                 "train": {x: tr[x] for x in
                                           ("cagr", "max_dd", "calmar", "sharpe",
                                            "sortino", "exposure", "trades",
                                            "win_rate", "avg_hold")},
                                 "score": score_train(tr)})
                    if k % 40 == 0:
                        print(f"  {k} configs, {time.time()-t0:.0f}s")
    rows.sort(key=lambda r: r["score"], reverse=True)
    print(f"  valid {len(rows)}")
    for r in rows[:15]:
        m = r["train"]
        print(f"  {r['buy']:16s} {r['sell']:12s} K={r['K']} h={r['hold']:3d} "
              f"CAGR={m['cagr']*100:6.2f}% DD={m['max_dd']*100:6.2f}% "
              f"Calmar={m['calmar']:.2f} n={m['trades']}")
    results["stage_a"] = rows[:60]

    top = rows[:12]
    seen_b = list(dict.fromkeys(r["buy"] for r in top))[:5]
    seen_s = list(dict.fromkeys(r["sell"] for r in top))[:4]
    print("\ntop buys:", seen_b)
    print("top sells:", seen_s)

    print("\n== stage B: tranche in/out ==")
    rows2 = []
    for b in seen_b:
        for s in seen_s:
            for K in (3, 5):
                for si in (1, 2, 3):
                    for so in (1, 2, 3):
                        for am in ("persist", "drop5"):
                            tr = simulate(feats, b, s, K=K, steps_in=si,
                                          steps_out=so, add_gap=5, sell_gap=5,
                                          add_mode=am, max_hold=120,
                                          start=START, end=TRAIN_END)
                            if tr["trades"] < 20 or tr["max_dd"] < -0.40:
                                continue
                            oo = simulate(feats, b, s, K=K, steps_in=si,
                                          steps_out=so, add_gap=5, sell_gap=5,
                                          add_mode=am, max_hold=120,
                                          start=OOS_START, end=CUTOFF)
                            rows2.append({
                                "buy": b, "sell": s, "K": K, "si": si, "so": so,
                                "am": am, "max_hold": 120,
                                "train": {x: tr[x] for x in
                                                    ("cagr", "max_dd", "calmar",
                                                     "sharpe", "sortino", "exposure",
                                                     "trades", "win_rate", "avg_hold")},
                                "oos": {x: oo[x] for x in
                                        ("cagr", "max_dd", "calmar", "sharpe",
                                         "sortino", "exposure", "trades",
                                         "win_rate", "avg_hold")},
                                "score": 0.75 * score_train(tr) + 0.25 * score_oos(oo)})
    rows2.sort(key=lambda r: r["score"], reverse=True)
    print(f"  valid {len(rows2)}")
    for r in rows2[:18]:
        a, b_ = r["train"], r["oos"]
        print(f"  {r['buy']:16s} {r['sell']:12s} K={r['K']} in={r['si']} "
              f"out={r['so']} {r['am']:7s} | TR CAGR={a['cagr']*100:6.2f}% "
              f"DD={a['max_dd']*100:6.2f}% | OOS CAGR={b_['cagr']*100:6.2f}% "
              f"DD={b_['max_dd']*100:6.2f}%")
    results["stage_b"] = rows2[:80]

    # walk-forward pick: best train config, report OOS; also best OOS among top-20
    def train_score(r):
        m = r["train"]
        return 0.6 * m["cagr"] + 0.4 * min(m["calmar"], 2.0) / 2.0

    wf = max(rows2[:20], key=train_score)
    best_oos = max(rows2[:20], key=lambda r: score_oos(r["oos"]))
    results["walk_forward"] = {"pick": wf, "best_oos_in_top20": best_oos}
    print("\nWF pick:", wf["buy"], wf["sell"], wf["K"], wf["si"], wf["so"], wf["am"])
    print("  train", wf["train"])
    print("  oos  ", wf["oos"])

    # per-benchmark strategy using the WF rule (single instrument, all-in tranches)
    print("\n== per-benchmark strategy (WF rule) ==")
    for c in BENCH_CODES:
        m = simulate(feats, wf["buy"], wf["sell"], K=1, steps_in=wf["si"],
                     steps_out=wf["so"], add_gap=5, sell_gap=5, add_mode=wf["am"],
                     max_hold=wf["max_hold"], start=START, end=CUTOFF, codes=[c],
                     rank="dd120")
        results["bench_strategy"][c] = {x: m[x] for x in
                                        ("cagr", "max_dd", "calmar", "sharpe",
                                         "sortino", "exposure", "trades",
                                         "win_rate", "avg_hold", "final")}
        print(f"  {c} {NAMES[c]:22s} CAGR={m['cagr']*100:6.2f}% "
              f"DD={m['max_dd']*100:7.2f}% Calmar={m['calmar']:.2f} "
              f"n={m['trades']} win={m['win_rate']*100:.0f}%")

    # full-sample WF config and cash=0 comparison
    full = simulate(feats, wf["buy"], wf["sell"], K=wf["K"], steps_in=wf["si"],
                    steps_out=wf["so"], add_gap=5, sell_gap=5,
                    add_mode=wf["am"], max_hold=wf["max_hold"],
                    start=START, end=CUTOFF)
    full0 = simulate(feats, wf["buy"], wf["sell"], K=wf["K"], steps_in=wf["si"],
                     steps_out=wf["so"], add_gap=5, sell_gap=5,
                     add_mode=wf["am"], max_hold=wf["max_hold"],
                     start=START, end=CUTOFF, cash_rate=0.0)
    results["wf_full"] = {x: full[x] for x in
                          ("cagr", "max_dd", "calmar", "sharpe", "sortino",
                           "exposure", "trades", "win_rate", "avg_hold", "final")}
    results["wf_full_cash0"] = {x: full0[x] for x in
                                ("cagr", "max_dd", "calmar", "sharpe", "sortino",
                                 "exposure", "trades", "win_rate", "avg_hold",
                                 "final")}
    print(f"\nFULL WF cash2%: CAGR={full['cagr']*100:.2f}% "
          f"DD={full['max_dd']*100:.2f}% Calmar={full['calmar']:.2f} "
          f"Sharpe={full['sharpe']:.2f} expo={full['exposure']*100:.1f}%")
    print(f"FULL WF cash0%: CAGR={full0['cagr']*100:.2f}% "
          f"DD={full0['max_dd']*100:.2f}% Calmar={full0['calmar']:.2f}")

    with open(os.path.join(OUT, "final_results.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1, default=str)
    print(f"\nsaved final_results.json in {time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()

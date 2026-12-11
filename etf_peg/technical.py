# -*- coding: utf-8 -*-
"""因果技术指标：RSI(14)、ADX(14)、pos20、dd120。

只使用当日及之前的数据，不引入未来信息。用于 Web 历史图展示，
回测仍使用 study_*.py 里的后复权序列，两者口径在除息日附近可能略有差异。
"""
from __future__ import annotations

import bisect
from collections import deque
from typing import Dict, List, Optional


def wilder_smooth(values: List[Optional[float]], n: int) -> List[Optional[float]]:
    """Wilder 平滑。前 n 个有效值取均值作为种子，之后递推。"""
    out: List[Optional[float]] = [None] * len(values)
    start = None
    for i in range(len(values)):
        seq = values[i:i + n]
        if len(seq) == n and all(v is not None for v in seq):
            start = i
            break
    if start is None:
        return out
    prev = sum(values[start:start + n]) / n
    out[start + n - 1] = prev
    for i in range(start + n, len(values)):
        v = values[i]
        if v is None:
            continue
        prev = (prev * (n - 1) + v) / n
        out[i] = prev
    return out


def rsi(closes: List[Optional[float]], n: int = 14) -> List[Optional[float]]:
    """Wilder RSI。"""
    m = len(closes)
    out: List[Optional[float]] = [None] * m
    if m <= n:
        return out
    gains: List[Optional[float]] = [None] * m
    losses: List[Optional[float]] = [None] * m
    for i in range(1, m):
        a, b = closes[i], closes[i - 1]
        if a is None or b is None:
            continue
        gains[i] = max(a - b, 0.0)
        losses[i] = max(b - a, 0.0)
    ag = sum(gains[1:n + 1]) / n if all(x is not None for x in gains[1:n + 1]) else None
    al = sum(losses[1:n + 1]) / n if all(x is not None for x in losses[1:n + 1]) else None
    if ag is None or al is None:
        return out
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n + 1, m):
        if gains[i] is None or losses[i] is None:
            continue
        ag = (ag * (n - 1) + gains[i]) / n
        al = (al * (n - 1) + losses[i]) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def adx(highs: List[Optional[float]], lows: List[Optional[float]],
        closes: List[Optional[float]], n: int = 14):
    """Wilder ADX / +DI / -DI。返回 (adx, plus_di, minus_di)。"""
    m = len(closes)
    tr: List[Optional[float]] = [None] * m
    pdm: List[Optional[float]] = [None] * m
    ndm: List[Optional[float]] = [None] * m
    for i in range(1, m):
        h, l, pc = highs[i], lows[i], closes[i - 1]
        ph, pl = highs[i - 1], lows[i - 1]
        if None in (h, l, pc, ph, pl):
            continue
        tr[i] = max(h - l, abs(h - pc), abs(l - pc))
        up, dn = h - ph, pl - l
        pdm[i] = up if up > dn and up > 0 else 0.0
        ndm[i] = dn if dn > up and dn > 0 else 0.0
    atr = wilder_smooth(tr, n)
    sp = wilder_smooth(pdm, n)
    sn = wilder_smooth(ndm, n)
    dip: List[Optional[float]] = [None] * m
    din: List[Optional[float]] = [None] * m
    dx: List[Optional[float]] = [None] * m
    for i in range(m):
        if atr[i] and atr[i] > 0 and sp[i] is not None and sn[i] is not None:
            dip[i] = 100.0 * sp[i] / atr[i]
            din[i] = 100.0 * sn[i] / atr[i]
            if dip[i] + din[i] > 0:
                dx[i] = 100.0 * abs(dip[i] - din[i]) / (dip[i] + din[i])
    return wilder_smooth(dx, n), dip, din


def rolling_max(values: List[Optional[float]], n: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    q = deque()
    for i, v in enumerate(values):
        if v is None:
            continue
        while q and (values[q[-1]] is None or values[q[-1]] <= v):
            q.pop()
        q.append(i)
        while q and q[0] <= i - n:
            q.popleft()
        out[i] = values[q[0]]
    return out


def rolling_min(values: List[Optional[float]], n: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    q = deque()
    for i, v in enumerate(values):
        if v is None:
            continue
        while q and (values[q[-1]] is None or values[q[-1]] >= v):
            q.pop()
        q.append(i)
        while q and q[0] <= i - n:
            q.popleft()
        out[i] = values[q[0]]
    return out


def _round(v: Optional[float], n: int) -> Optional[float]:
    return None if v is None else round(float(v), n)


def compute(kline_rows: List[dict]) -> Dict[str, dict]:
    """输入升序 K 线 [{date,o,h,l,c}]，输出 {date: 四指标}。"""
    if not kline_rows:
        return {}
    dates = [r.get("date") for r in kline_rows]
    closes = [r.get("c") for r in kline_rows]
    highs = [r.get("h") for r in kline_rows]
    lows = [r.get("l") for r in kline_rows]

    rsi14 = rsi(closes, 14)
    if all(h is not None for h in highs) and all(l is not None for l in lows):
        adx14, _, _ = adx(highs, lows, closes, 14)
        hi20 = rolling_max(highs, 20)
        lo20 = rolling_min(lows, 20)
        pos20 = []
        for i in range(len(closes)):
            if closes[i] is None or hi20[i] is None or lo20[i] is None \
                    or hi20[i] <= lo20[i]:
                pos20.append(None)
            else:
                v = (closes[i] - lo20[i]) / (hi20[i] - lo20[i])
                pos20.append(min(1.0, max(0.0, v)))
    else:
        adx14 = [None] * len(closes)
        pos20 = [None] * len(closes)

    max120 = rolling_max(closes, 120)
    dd120 = [closes[i] / max120[i] - 1
             if max120[i] not in (None, 0) and closes[i] is not None else None
             for i in range(len(closes))]

    out: Dict[str, dict] = {}
    for i, d in enumerate(dates):
        if not d:
            continue
        out[d] = {
            "rsi14": _round(rsi14[i], 2),
            "adx14": _round(adx14[i], 2),
            "pos20": _round(pos20[i], 4),
            "dd120": _round(dd120[i], 4),
        }
    return out


def _repair_splits(rows: List[dict]) -> List[dict]:
    """修复净值兜底序列里的份额折算/拆分。

    净值接口不做复权，折算日常出现 >45% 的单日跳变（如 512220 的 2.73→0.92）。
    这里把所有更早的价格乘以折算比例，使序列连续；只用于展示指标。
    """
    if len(rows) < 2:
        return rows
    out = [dict(r) for r in rows]
    scale = [1.0] * len(out)
    for i in range(1, len(out)):
        a, b = out[i - 1].get("c"), out[i].get("c")
        if not a or not b:
            continue
        ratio = b / a
        if ratio < 0.55 or ratio > 1.8:
            for j in range(i):
                scale[j] *= ratio
    for i, r in enumerate(out):
        if scale[i] == 1.0:
            continue
        for k in ("o", "h", "l", "c"):
            if r.get(k) is not None:
                r[k] = r[k] * scale[i]
    return out


def _prepare_rows(kline: dict) -> List[dict]:
    rows = kline.get("rows") or []
    if kline.get("kind") == "fund":
        rows = _repair_splits(rows)
        # 净值没有真实日内高低，用收盘价当高低，避免折算日的高低价污染 pos20/ADX
        for r in rows:
            r["o"] = r["h"] = r["l"] = r.get("c")
    return rows


def kline_history(code: str) -> List[dict]:
    """仅技术指标的历史序列（供没有 etf_daily 估值的标的兜底）。"""
    try:
        from . import datasource as ds
        kline = ds.fetch_etf_kline(code)
        rows = _prepare_rows(kline)
        by_date = compute(rows)
    except Exception:  # noqa: BLE001
        return []
    out = [{"date": d, **vals} for d, vals in by_date.items()]
    out.sort(key=lambda x: x["date"], reverse=True)
    return out


def latest(code: str) -> Optional[dict]:
    """最新交易日的技术指标 + 策略买点标记。

    数据不足 130 个交易日、行情失败或指标未成形时返回 None；
    worker 会把 None 计入失败数，不中断整批扫描。
    """
    try:
        from . import datasource as ds
        kline = ds.fetch_etf_kline(code)
        rows = _prepare_rows(kline)
        if len(rows) < 130:
            return None
        last = rows[-1]
        close = last.get("c")
        if close is None:
            return None
        vals = compute(rows).get(last.get("date"))
        if not vals:
            return None
        rsi14, adx14 = vals.get("rsi14"), vals.get("adx14")
        return {
            "date": last.get("date"),
            "close": round(float(close), 4),
            "rsi14": rsi14,
            "adx14": adx14,
            "pos20": vals.get("pos20"),
            "dd120": vals.get("dd120"),
            "buy": bool(rsi14 is not None and adx14 is not None
                        and rsi14 < 30 and adx14 > 20),
        }
    except Exception:  # noqa: BLE001
        return None


def enrich_history(rows: List[dict], code: str) -> List[dict]:
    """把技术指标按日期合并进 store.get_history() 的日快照（降序）。

    行情失败、场外基金净值（无 high/low）或历史不足时补 None，
    不影响原有估值/PEG 字段。
    """
    fields = ("rsi14", "adx14", "pos20", "dd120")
    try:
        from . import datasource as ds
        kline = ds.fetch_etf_kline(code)
        krows = _prepare_rows(kline)
        if not krows:
            raise ValueError("no rows")
        by_date = compute(krows)
    except Exception:  # noqa: BLE001
        by_date = {}

    if not by_date:
        for r in rows:
            for f in fields:
                r[f] = None
        return rows

    dates = sorted(by_date)
    for r in rows:
        d = r.get("date")
        vals = None
        if d:
            pos = bisect.bisect_right(dates, d) - 1
            if pos >= 0:
                vals = by_date[dates[pos]]
        for f in fields:
            r[f] = vals.get(f) if vals else None
    return rows

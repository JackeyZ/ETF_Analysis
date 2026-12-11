"""基金 / 债券 / 宽基 ETF 的定期再平衡资产配置研究。

数据：ETF 用腾讯后复权日线，主动基金用天天基金累计净值；均为收盘可得数据。
回测：训练期 2018-01-01 至 2024-12-31，样本外 2025-01-01 至今。
成本：每次换仓按成交额的 10bp 单边计入。
"""

import json
import os
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from itertools import combinations

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "study_out")
CACHE_PATH = os.path.join(OUT, "rebalance_data.json")
RESULT_PATH = os.path.join(OUT, "rebalance_results.json")
STRICT_RESULT_PATH = os.path.join(OUT, "rebalance_strict_results.json")
LOWDD_FINAL_PATH = os.path.join(OUT, "rebalance_lowdd_final.json")
ETF_ONLY_PATH = os.path.join(OUT, "rebalance_etf_only.json")
ETF_ONLY_FINAL_PATH = os.path.join(OUT, "rebalance_etf_only_final.json")
CUTOFF = "2026-12-10"
TRAIN_END = "2024-12-31"
OOS_START = "2025-01-01"
COST = 0.001
TRADING_DAYS = 244

BROAD_ETFS = {
    "510300": "沪深300ETF",
    "510210": "上证指数ETF",
    "510500": "中证500ETF",
    "512100": "中证1000ETF",
    "159915": "创业板ETF",
    "512890": "红利低波ETF",
    "588000": "科创50ETF",
}
BOND_ETFS = {
    "511010": "国债ETF",
    "511260": "十年国债ETF",
    "511220": "城投债ETF",
    "511030": "公司债ETF",
    "159972": "5年地债ETF",
}
ACTIVE_FUNDS = {
    "161005": "富国天惠成长",
    "163406": "兴全合润",
    "260108": "景顺长城新兴成长",
    "000001": "华夏成长",
    "110022": "易方达消费行业",
}
ASSET_NAMES = {**BROAD_ETFS, **BOND_ETFS, **ACTIVE_FUNDS}

# 严格约束：基金 + 债券 ETF + 传统宽基 ETF，不含策略/行业 ETF。
STRICT_FUNDS = ("163406", "161005", "260108", "000001", "110022")
STRICT_BONDS = ("511010", "511220", "511260")
STRICT_BROAD = ("510300", "510210", "510500", "512100", "159915")
INDUSTRY_ETFS = {
    "512000": "券商ETF", "512010": "医药ETF", "512070": "证券保险ETF",
    "512220": "中证TMT ETF", "512400": "有色ETF", "512660": "军工ETF",
    "512800": "银行ETF", "512880": "证券ETF", "512980": "传媒ETF",
    "513050": "中概互联网ETF", "159920": "恒生ETF", "159928": "消费ETF",
    "159938": "医药ETF广发",
}
EQUITY_ETFS = {**{code: BROAD_ETFS[code] for code in STRICT_BROAD}, **INDUSTRY_ETFS}
ALL_NAMES = {**ASSET_NAMES, **INDUSTRY_ETFS}
STRICT_START = "2019-01-02"
MAX_DD_LIMIT = -0.05

HEADERS = {"User-Agent": "Mozilla/5.0"}
FUND_HEADERS = {**HEADERS, "Referer": "https://fundf10.eastmoney.com/"}


def http_json(url, headers=None, attempts=3):
    """Fetch JSON with bounded retries."""
    last_error = None
    for attempt in range(attempts):
        try:
            request = urllib.request.Request(url, headers=headers or HEADERS)
            with urllib.request.urlopen(request, timeout=25) as response:
                return json.loads(response.read().decode("utf-8", "ignore"))
        except Exception as error:  # noqa: BLE001 - network failures vary by source
            last_error = error
            time.sleep(0.5 * (attempt + 1))
    raise RuntimeError(f"HTTP failed: {type(last_error).__name__}: {last_error}")


def exchange_prefix(code):
    return "sh" if code.startswith(("51", "56", "58")) else "sz"


def fetch_etf_hfq(code):
    """Return date -> hfq close for one exchange-traded fund."""
    symbol = exchange_prefix(code) + code
    rows = {}
    for year in range(2014, 2027, 2):
        begin = f"{year}-01-01"
        end = min(f"{year + 1}-12-31", CUTOFF)
        params = urllib.parse.quote(f"{symbol},day,{begin},{end},640,hfq")
        payload = http_json("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=" + params)
        node = (payload.get("data") or {}).get(symbol) or {}
        bars = node.get("hfqday") or node.get("day") or []
        for bar in bars:
            if bar[0] <= CUTOFF:
                rows[bar[0]] = float(bar[2])
    return rows


def fetch_fund_page(code, page):
    """Fetch one page of cumulative NAV history."""
    query = urllib.parse.urlencode({
        "fundCode": code,
        "pageIndex": page,
        "pageSize": 20,
        "startDate": "2016-01-01",
        "endDate": CUTOFF,
    })
    payload = http_json("https://api.fund.eastmoney.com/f10/lsjz?" + query, FUND_HEADERS)
    return ((payload.get("Data") or {}).get("LSJZList") or []), payload.get("TotalCount") or 0


def fetch_fund_nav(code):
    """Return date -> cumulative NAV for one open-end fund."""
    first_page, total_count = fetch_fund_page(code, 1)
    page_count = min(200, (total_count + 19) // 20)
    rows = {}
    for item in first_page:
        value = item.get("LJJZ") or item.get("DWJZ")
        if value:
            rows[item["FSRQ"]] = float(value)

    def fetch_other(page):
        return fetch_fund_page(code, page)[0]

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(fetch_other, page) for page in range(2, page_count + 1)]
        for future in as_completed(futures):
            for item in future.result():
                value = item.get("LJJZ") or item.get("DWJZ")
                if value:
                    rows[item["FSRQ"]] = float(value)
    return rows


def fetch_all_prices():
    """Fetch and cache all candidate series."""
    prices = {}
    if os.path.exists(CACHE_PATH):
        with open(CACHE_PATH, encoding="utf-8") as handle:
            prices = json.load(handle)
        if all(prices.get(code) for code in ALL_NAMES):
            return prices

    print("fetching ETF hfq prices ...")
    for code in list(BROAD_ETFS) + list(BOND_ETFS) + list(INDUSTRY_ETFS):
        if prices.get(code):
            continue
        prices[code] = fetch_etf_hfq(code)
        dates = sorted(prices[code])
        print(f"  {code} {ALL_NAMES[code]:<12} {len(dates):5d} "
              f"{dates[0] if dates else '-'}..{dates[-1] if dates else '-'}")

    print("fetching fund cumulative NAV ...")
    for code in ACTIVE_FUNDS:
        if prices.get(code):
            continue
        prices[code] = fetch_fund_nav(code)
        dates = sorted(prices[code])
        print(f"  {code} {ALL_NAMES[code]:<12} {len(dates):5d} "
              f"{dates[0] if dates else '-'}..{dates[-1] if dates else '-'}")

    os.makedirs(OUT, exist_ok=True)
    with open(CACHE_PATH, "w", encoding="utf-8") as handle:
        json.dump(prices, handle, ensure_ascii=False)
    return prices


def trading_dates(prices):
    """Use the longest ETF series as the trading calendar."""
    calendar = max((sorted(prices[code]) for code in BROAD_ETFS), key=len)
    return [day for day in calendar if day <= CUTOFF]


def daily_returns(prices, dates):
    """Align all series to the calendar, carrying fund NAV forward when absent."""
    aligned = {}
    for code, series in prices.items():
        values = []
        last = None
        for day in dates:
            if series.get(day) is not None:
                last = series[day]
            values.append(last)
        aligned[code] = values
    return aligned


def period_indices(dates, rule):
    """Return rebalance day indices for a calendar rule."""
    if rule == "none":
        return set()
    if rule == "daily":
        return set(range(len(dates)))
    indices = set()
    previous_key = None
    for index, day in enumerate(dates):
        if rule in ("weekly", "biweekly"):
            parsed = date.fromisoformat(day)
            year, week, _ = parsed.isocalendar()
            key = (year, week) if rule == "weekly" else (year, (week - 1) // 2)
        elif rule in ("monthly", "bimonthly"):
            month = int(day[5:7])
            key = day[:7] if rule == "monthly" else (day[:4], (month - 1) // 2)
        elif rule == "quarterly":
            key = (day[:4], (int(day[5:7]) - 1) // 3)
        elif rule == "semiannual":
            key = (day[:4], (int(day[5:7]) - 1) // 6)
        elif rule == "annual":
            key = day[:4]
        else:
            raise ValueError(f"unknown rebalance rule: {rule}")
        if key != previous_key:
            indices.add(index)
            previous_key = key
    return indices


def band_indices(dates, aligned, codes, weights, band):
    """Return days where any asset drifts more than band (percentage points)."""
    indices = set()
    start = next(i for i in range(len(dates)) if all(aligned[c][i] is not None for c in codes))
    values = list(weights)
    for index in range(start + 1, len(dates)):
        for position, code in enumerate(codes):
            previous = aligned[code][index - 1]
            current = aligned[code][index]
            if previous and current:
                values[position] *= current / previous
        total = sum(values)
        if any(abs(values[position] / total - weights[position]) > band
               for position in range(len(codes))):
            indices.add(index)
            values = [total * weight for weight in weights]
    return indices


def performance(equity_curve, dates):
    """Compute annualized return and risk metrics from a daily equity curve."""
    if not equity_curve or equity_curve[-1] <= 0:
        return None
    years = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days / 365.25
    growth = equity_curve[-1] / equity_curve[0]
    cagr = growth ** (1 / years) - 1
    peak = equity_curve[0]
    max_dd = 0.0
    daily_returns_list = []
    for index, value in enumerate(equity_curve):
        peak = max(peak, value)
        max_dd = min(max_dd, value / peak - 1)
        if index:
            daily_returns_list.append(value / equity_curve[index - 1] - 1)
    mean = sum(daily_returns_list) / len(daily_returns_list)
    variance = sum((item - mean) ** 2 for item in daily_returns_list) / len(daily_returns_list)
    volatility = variance ** 0.5 * TRADING_DAYS ** 0.5
    sharpe = (mean * TRADING_DAYS) / volatility if volatility else 0.0
    return {
        "cagr": cagr,
        "max_dd": max_dd,
        "vol": volatility,
        "sharpe": sharpe,
        "calmar": cagr / abs(max_dd) if max_dd else 0.0,
    }


def run_backtest(aligned, dates, codes, weights, rebalances, start, end, splits=None):
    """Backtest a fixed-weight portfolio and optionally score subperiods."""
    first = next(i for i, day in enumerate(dates) if day >= start)
    last = max(i for i, day in enumerate(dates) if day <= end)
    first = max(first, next(i for i in range(len(dates))
                            if all(aligned[c][i] is not None for c in codes)))
    if first >= last:
        return None

    values = [(1 - COST) * weight for weight in weights]
    equity = []
    turnover_total = 1.0
    rebalance_count = 0
    for index in range(first, last + 1):
        if index > first:
            total = sum(values)
            for position, code in enumerate(codes):
                previous, current = aligned[code][index - 1], aligned[code][index]
                if previous and current:
                    values[position] *= current / previous
            if index in rebalances:
                traded = sum(abs(value - total * weight)
                             for value, weight in zip(values, weights))
                cost = traded * COST
                values = [(total - cost) * weight for weight in weights]
                turnover_total += traded / total
                rebalance_count += 1
        equity.append(sum(values))

    curve_dates = dates[first:last + 1]
    metrics = performance(equity, curve_dates)
    if metrics is None:
        return None
    metrics.update({
        "start": curve_dates[0],
        "end": curve_dates[-1],
        "rebalances": rebalance_count,
        "turnover": turnover_total,
    })
    for label, (split_start, split_end) in (splits or {}).items():
        left = next(i for i, day in enumerate(curve_dates) if day >= split_start)
        right = max(i for i, day in enumerate(curve_dates) if day <= split_end)
        metrics[label] = (performance(equity[left:right + 1], curve_dates[left:right + 1])
                          if left < right else None)
    return metrics


def weight_combinations(asset_count, step=10):
    """Generate weights that sum to 100%."""
    if asset_count == 2:
        for first in range(step, 100, step):
            yield (first / 100, (100 - first) / 100)
    elif asset_count == 3:
        for first in range(step, 100, step):
            for second in range(step, 100 - first, step):
                yield (first / 100, second / 100, (100 - first - second) / 100)


COMMON_START = "2019-01-18"
PERIODIC_RULES = ("none", "daily", "weekly", "biweekly", "monthly", "bimonthly",
                  "quarterly", "semiannual", "annual")
FIXED_PERIOD_RULES = tuple(rule for rule in PERIODIC_RULES if rule != "none")
BANDS = {"band_5": 0.05, "band_10": 0.10, "band_20": 0.20}
SPLITS = {"train": (COMMON_START, TRAIN_END), "oos": (OOS_START, CUTOFF)}
STRICT_SPLITS = {"train": (STRICT_START, TRAIN_END), "oos": (OOS_START, CUTOFF)}


def add_top(pool, item, key, limit=200):
    """Keep the best items of a pool without retaining every candidate."""
    pool.append(item)
    if len(pool) > limit:
        pool.sort(key=key, reverse=True)
        del pool[limit:]


def describe(item):
    """Human-readable one-line summary of a candidate."""
    holdings = "+".join(
        f"{ALL_NAMES[code]}({code}) {weight:.0%}"
        for code, weight in zip(item["codes"], item["weights"]))
    metrics = item["metrics"]
    train = metrics.get("train") or {}
    oos = metrics.get("oos") or {}
    return (f"{holdings:<60} {item['rule']:<12} "
            f"full {metrics['cagr']:7.2%} DD {metrics['max_dd']:7.2%} "
            f"train {train.get('cagr', float('nan')):7.2%} "
            f"oos {oos.get('cagr', float('nan')):7.2%}")


def strict_periodic_search(dates, aligned):
    """Rank fund + bond ETF + broad ETF portfolios with fixed-period rebalancing."""
    schedules = {rule: period_indices(dates, rule) for rule in FIXED_PERIOD_RULES}
    results = []
    for fund in STRICT_FUNDS:
        for bond in STRICT_BONDS:
            for broad in STRICT_BROAD:
                codes = [fund, bond, broad]
                for weights in weight_combinations(3, step=10):
                    for rule, schedule in schedules.items():
                        metrics = run_backtest(aligned, dates, codes, weights,
                                               schedule, STRICT_START, CUTOFF,
                                               STRICT_SPLITS)
                        if metrics:
                            results.append({"codes": codes, "weights": weights,
                                            "rule": rule, "metrics": metrics})

    by_cagr = sorted(results, key=lambda item: item["metrics"]["cagr"], reverse=True)
    by_train = sorted(results, key=lambda item: item["metrics"]["train"]["cagr"],
                      reverse=True)
    by_oos = sorted(results, key=lambda item: item["metrics"]["oos"]["cagr"],
                    reverse=True)
    low_dd = [item for item in results if item["metrics"]["max_dd"] >= MAX_DD_LIMIT]
    by_low_dd = sorted(low_dd, key=lambda item: item["metrics"]["cagr"], reverse=True)
    low_dd_rule_best = {}
    for rule in FIXED_PERIOD_RULES:
        candidates = [item for item in low_dd if item["rule"] == rule]
        if candidates:
            low_dd_rule_best[rule] = max(candidates,
                                         key=lambda item: item["metrics"]["cagr"])
    rule_best = {}
    for rule in FIXED_PERIOD_RULES:
        candidates = [item for item in results if item["rule"] == rule]
        if candidates:
            rule_best[rule] = max(candidates,
                                  key=lambda item: item["metrics"]["cagr"])

    payload = {"start": STRICT_START, "end": CUTOFF,
               "universe": {"fund": list(STRICT_FUNDS), "bond": list(STRICT_BONDS),
                            "broad": list(STRICT_BROAD)},
               "top_full": by_cagr[:100], "top_train": by_train[:100],
               "top_oos": by_oos[:100], "best_by_rule": rule_best,
               "max_dd_limit": MAX_DD_LIMIT, "low_dd_count": len(low_dd),
               "top_low_dd": by_low_dd[:100],
               "best_by_rule_low_dd": low_dd_rule_best}
    with open(STRICT_RESULT_PATH, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=1)
    return payload


def refine_low_dd(dates, aligned):
    """Refine the best low-drawdown triples with 1% weight granularity."""
    with open(STRICT_RESULT_PATH, encoding="utf-8") as handle:
        strict = json.load(handle)
    triples = []
    for item in strict["top_low_dd"]:
        candidate = tuple(item["codes"])
        if candidate not in triples:
            triples.append(candidate)
        if len(triples) == 3:
            break

    schedules = {rule: period_indices(dates, rule) for rule in FIXED_PERIOD_RULES}
    results = []
    for codes in triples:
        for fund_percent in range(5, 21):
            for broad_percent in range(5, 21):
                bond_percent = 100 - fund_percent - broad_percent
                if not 70 <= bond_percent <= 90:
                    continue
                weights = (fund_percent / 100, bond_percent / 100, broad_percent / 100)
                for rule, schedule in schedules.items():
                    metrics = run_backtest(aligned, dates, list(codes), weights,
                                           schedule, STRICT_START, CUTOFF,
                                           STRICT_SPLITS)
                    if metrics and metrics["max_dd"] >= MAX_DD_LIMIT:
                        results.append({"codes": list(codes), "weights": weights,
                                        "rule": rule, "metrics": metrics})

    results.sort(key=lambda item: item["metrics"]["cagr"], reverse=True)
    payload = {"step": 0.01, "max_dd_limit": MAX_DD_LIMIT,
               "count": len(results), "top": results[:200]}
    with open(LOWDD_FINAL_PATH, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=1)
    return payload


def etf_only_search(dates, aligned):
    """Rank bond + broad/industry ETF portfolios with drawdown under the limit."""
    schedules = {rule: period_indices(dates, rule) for rule in FIXED_PERIOD_RULES}
    results = []

    def evaluate(codes, weights):
        for rule, schedule in schedules.items():
            metrics = run_backtest(aligned, dates, codes, weights, schedule,
                                   STRICT_START, CUTOFF, STRICT_SPLITS)
            if metrics and metrics["max_dd"] >= MAX_DD_LIMIT:
                results.append({"codes": codes, "weights": weights,
                                "rule": rule, "metrics": metrics})

    for bond in STRICT_BONDS:
        for equity in EQUITY_ETFS:
            for weights in weight_combinations(2):
                evaluate([bond, equity], weights)

    best_per_equity = {}
    for item in results:
        equity = item["codes"][1]
        if equity not in best_per_equity or \
                item["metrics"]["cagr"] > best_per_equity[equity]["metrics"]["cagr"]:
            best_per_equity[equity] = item
    top_equities = sorted(best_per_equity,
                          key=lambda code: best_per_equity[code]["metrics"]["cagr"],
                          reverse=True)[:8]

    for bond in STRICT_BONDS:
        for first, second in combinations(top_equities, 2):
            codes = [bond, first, second]
            for weights in weight_combinations(3):
                evaluate(codes, weights)

    results.sort(key=lambda item: item["metrics"]["cagr"], reverse=True)
    payload = {"start": STRICT_START, "end": CUTOFF,
               "max_dd_limit": MAX_DD_LIMIT, "count": len(results),
               "top_equities": top_equities,
               "top_full": results[:200]}
    with open(ETF_ONLY_PATH, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=1)
    return payload


def refine_etf_only(dates, aligned):
    """Refine the top bond + two-equity-ETF allocations at 1% granularity."""
    with open(ETF_ONLY_PATH, encoding="utf-8") as handle:
        search = json.load(handle)
    triples = []
    for item in search["top_full"]:
        if len(item["codes"]) != 3:
            continue
        candidate = tuple(item["codes"])
        if candidate not in triples:
            triples.append(candidate)
        if len(triples) == 4:
            break

    rules = ("biweekly", "semiannual", "annual", "quarterly")
    schedules = {rule: period_indices(dates, rule) for rule in rules}
    results = []
    for codes in triples:
        for first_percent in range(5, 41):
            for second_percent in range(5, 41):
                bond_percent = 100 - first_percent - second_percent
                if not 50 <= bond_percent <= 90:
                    continue
                weights = (bond_percent / 100, first_percent / 100,
                           second_percent / 100)
                for rule, schedule in schedules.items():
                    metrics = run_backtest(aligned, dates, list(codes), weights,
                                           schedule, STRICT_START, CUTOFF,
                                           STRICT_SPLITS)
                    if metrics and metrics["max_dd"] >= MAX_DD_LIMIT:
                        results.append({"codes": list(codes), "weights": weights,
                                        "rule": rule, "metrics": metrics})

    results.sort(key=lambda item: item["metrics"]["cagr"], reverse=True)
    payload = {"step": 0.01, "max_dd_limit": MAX_DD_LIMIT,
               "count": len(results), "top": results[:200]}
    with open(ETF_ONLY_FINAL_PATH, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=1)
    return payload


def main():
    prices = fetch_all_prices()
    dates = trading_dates(prices)
    aligned = daily_returns(prices, dates)
    print(f"calendar: {len(dates)} days {dates[0]}..{dates[-1]}")

    schedules = {rule: period_indices(dates, rule) for rule in PERIODIC_RULES}
    pools = {name: [] for name in ("full", "train", "oos", "bond", "periodic")}
    rule_best = {}

    def consider(codes, weights):
        all_schedules = dict(schedules)
        for label, band in BANDS.items():
            all_schedules[label] = band_indices(dates, aligned, codes, weights, band)
        for rule, schedule in all_schedules.items():
            metrics = run_backtest(aligned, dates, codes, weights, schedule,
                                   COMMON_START, CUTOFF, SPLITS)
            if not metrics:
                continue
            item = {"codes": codes, "weights": weights, "rule": rule,
                    "metrics": metrics}
            add_top(pools["full"], item, lambda x: x["metrics"]["cagr"])
            if metrics["train"]:
                add_top(pools["train"], item,
                        lambda x: x["metrics"]["train"]["cagr"])
            if metrics["oos"]:
                add_top(pools["oos"], item,
                        lambda x: x["metrics"]["oos"]["cagr"])
            if any(code in BOND_ETFS for code in codes):
                add_top(pools["bond"], item, lambda x: x["metrics"]["cagr"])
            if rule in PERIODIC_RULES:
                add_top(pools["periodic"], item, lambda x: x["metrics"]["cagr"])
            if rule not in rule_best or metrics["cagr"] > rule_best[rule]["metrics"]["cagr"]:
                rule_best[rule] = item

    all_codes = list(ASSET_NAMES)
    print("searching two-asset portfolios ...")
    for first_index, first_code in enumerate(all_codes):
        for second_code in all_codes[first_index + 1:]:
            for weights in weight_combinations(2):
                consider([first_code, second_code], weights)

    single_scores = {}
    for code in all_codes:
        metrics = run_backtest(aligned, dates, [code], (1.0,), set(),
                               COMMON_START, CUTOFF, SPLITS)
        if metrics and metrics["train"]:
            single_scores[code] = metrics["train"]["cagr"]
    top_growth = sorted(single_scores, key=single_scores.get, reverse=True)[:6]
    top_bonds = sorted((code for code in single_scores if code in BOND_ETFS),
                       key=single_scores.get, reverse=True)[:3]
    triple_codes = sorted(set(top_growth + top_bonds))
    print(f"searching three-asset portfolios among {triple_codes} ...")
    for first_index, first_code in enumerate(triple_codes):
        for second_index, second_code in enumerate(triple_codes[first_index + 1:], first_index + 1):
            for third_code in triple_codes[second_index + 1:]:
                for weights in weight_combinations(3, step=20):
                    consider([first_code, second_code, third_code], weights)

    for name in pools:
        key = (lambda x: x["metrics"]["cagr"])
        if name == "train":
            key = lambda x: x["metrics"]["train"]["cagr"]
        if name == "oos":
            key = lambda x: x["metrics"]["oos"]["cagr"]
        pools[name].sort(key=key, reverse=True)

    with open(RESULT_PATH, "w", encoding="utf-8") as handle:
        json.dump({"pools": pools, "rule_best": rule_best,
                   "single_train": single_scores}, handle,
                  ensure_ascii=False, indent=1)

    print("\n== top 10 full-sample CAGR ==")
    for item in pools["full"][:10]:
        print(describe(item))
    print("\n== top 10 train CAGR ==")
    for item in pools["train"][:10]:
        print(describe(item))
    print("\n== top 10 OOS CAGR ==")
    for item in pools["oos"][:10]:
        print(describe(item))
    print("\n== top 10 with bond ==")
    for item in pools["bond"][:10]:
        print(describe(item))
    print("\n== best by rebalance rule ==")
    for rule in PERIODIC_RULES + tuple(BANDS):
        if rule in rule_best:
            print(f"{rule:<12} {describe(rule_best[rule])}")

    print("\nsearching strict fund + bond + broad ETF fixed-period portfolios ...")
    strict = strict_periodic_search(dates, aligned)
    print("\n== strict: top 15 by full-sample CAGR ==")
    for item in strict["top_full"][:15]:
        print(describe(item))
    print("\n== strict: best by fixed period ==")
    for rule in FIXED_PERIOD_RULES:
        if rule in strict["best_by_rule"]:
            print(f"{rule:<12} {describe(strict['best_by_rule'][rule])}")
    print(f"\n== strict: drawdown <= {MAX_DD_LIMIT:.0%}, "
          f"{strict['low_dd_count']} candidates, top 10 by CAGR ==")
    for item in strict["top_low_dd"][:10]:
        print(describe(item))
    print("\nrefining low-drawdown weights at 1% step ...")
    final = refine_low_dd(dates, aligned)
    print(f"\n== refined low-drawdown: {final['count']} candidates, top 5 ==")
    for item in final["top"][:5]:
        print(describe(item))

    print("\nsearching bond + broad/industry ETF portfolios ...")
    etf_only = etf_only_search(dates, aligned)
    print(f"\n== ETF-only: {etf_only['count']} candidates, top 10 by CAGR ==")
    for item in etf_only["top_full"][:10]:
        print(describe(item))
    print("\nrefining ETF-only allocations at 1% step ...")
    etf_final = refine_etf_only(dates, aligned)
    print(f"\n== refined ETF-only: {etf_final['count']} candidates, top 5 ==")
    for item in etf_final["top"][:5]:
        print(describe(item))


if __name__ == "__main__":
    main()

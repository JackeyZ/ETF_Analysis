"""Build a blind, pre-cutoff validation pack for an independent subagent.

The blind folder contains ONLY indicator snapshots as of each stated date.
No prices after a snapshot date, no future news, no backtest results.
Answer keys are written outside the blind folder for later scoring.
"""
import json
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import study_backtest as sb  # noqa: E402

BLIND = os.path.join(sb.OUT, "blind_test")
os.makedirs(BLIND, exist_ok=True)
SNAPSHOT_DATES = ["2025-01-27", "2025-03-31", "2025-06-30", "2025-09-30",
                  "2025-12-31", "2026-03-31", "2026-06-30"]
MAX_HOLD = 60
BUY_DD = -0.20
SELL_POS = 0.85


def rnd(x, n=4):
    return None if x is None or (isinstance(x, float) and x != x) else round(float(x), n)


def build_snapshots(feats):
    snap = []
    for dt in SNAPSHOT_DATES:
        entries = []
        for code, d in feats.items():
            if dt not in d["dates"]:
                continue
            i = d["dates"].index(dt)
            f = d["f"]
            entries.append({
                "code": code, "name": sb.NAMES[code], "date": dt,
                "close": rnd(f["c"][i] if "c" in f else d["c"][i], 3),
                "rsi14": rnd(f["rsi14"][i]),
                "dd60": rnd(f["dd60"][i]),
                "dd120": rnd(f["dd120"][i]),
                "pos20": rnd(f["pos20"][i]),
                "mom20": rnd(f["mom20"][i]),
                "mom60": rnd(f["mom60"][i]),
                "ma20_ma60": rnd(f["ma20_ma60"][i]),
                "px_ma60": rnd(f["px_ma60"][i]),
                "vol20": rnd(f["vol20"][i]),
                "vol_ratio": rnd(f["vol_ratio"][i]),
                "pe_ttm": rnd(f["pe"][i], 2),
                "pe_pct250": rnd(f["pe_pct250"][i]),
                "pb": rnd(f["pb"][i], 2),
                "pb_pct250": rnd(f["pb_pct250"][i]),
                "div_yield_pct": rnd(f["div_yield"][i], 2),
                "g_ttm": rnd(f["g_ttm"][i]),
                "peg": rnd(f["peg"][i], 2),
                "fundamental_report_date": f["report_date"][i] if "report_date" in f else None,
            })
        snap.append({"as_of": dt, "instruments": entries})
    return snap


def forward_outcome(feats, code, sig_date, max_hold=MAX_HOLD):
    """Enter next open; exit next open after pos20>0.85 or after max_hold days."""
    d = feats[code]
    dates, op = d["dates"], d["o"]
    if sig_date not in dates:
        return None
    i = dates.index(sig_date)
    if i + 1 >= len(dates):
        return None
    entry = op[i + 1]
    exit_i = min(i + max_hold + 1, len(dates) - 1)
    exit_px = op[exit_i]
    reason = "max_hold"
    for j in range(i + 1, min(i + max_hold + 1, len(dates))):
        p = d["f"]["pos20"][j]
        if p is not None and p > SELL_POS:
            exit_i = min(j + 1, len(dates) - 1)
            exit_px = op[exit_i]
            reason = "pos20>0.85"
            break
    return {"code": code, "signal_date": sig_date, "entry_date": dates[i + 1],
            "entry_px": round(entry, 4), "exit_date": dates[exit_i],
            "exit_px": round(exit_px, 4), "exit_reason": reason,
            "net_ret": round(exit_px / entry - 1 - 2 * sb.COST, 5)}


def buyhold_outcome(feats, code, dt, hold=60):
    d = feats[code]
    if dt not in d["dates"]:
        return None
    i = d["dates"].index(dt)
    j = min(i + hold, len(d["dates"]) - 1)
    return d["c"][j] / d["c"][i] - 1


def main():
    prices = sb.fetch_prices()
    pit = sb.load_pit()
    feats = sb.compute_features(prices, pit)
    snapshots = build_snapshots(feats)
    with open(os.path.join(BLIND, "snapshots.json"), "w", encoding="utf-8") as f:
        json.dump(snapshots, f, ensure_ascii=False, indent=1)

    strategy = f"""#  blind-test strategy rules (as of 2026-09-30 knowledge cutoff)

Universe: 25 A-share ETFs listed in snapshots.json.

Definitions (all computed from information available **on or before** the
snapshot's `as_of` date):
  close      = that day's unadjusted close
  dd120      = close / max(close over trailing 120 trading days) - 1  (<=0)
  pos20      = (close - min(low, 20d)) / (max(high, 20d) - min(low, 20d))
  rsi14      = Wilder 14-day RSI
  pe_pct250  = percentile of current PIT PE-TTM among trailing 250 daily PIT PE values

Rules:
  BUY  if dd120 < -0.20  (price at least 20% below its 120-day high)
  SELL if pos20 > 0.85   (price back in top 15% of the 20-day range)
         OR holding >= 60 trading days
  HOLD otherwise
  No stop-loss, no take-profit, no fundamental filter.

Execution assumption for scoring: signal at the as-of date's close,
entry/exit at the NEXT trading day's open, 10 bps cost per side.
Fundamental fields (PIT pe/pb/dividend/growth) are provided for context only;
the rule above deliberately does not use them as a filter.
"""
    with open(os.path.join(BLIND, "strategy.md"), "w", encoding="utf-8") as f:
        f.write(strategy)

    readme = """# Blind validation instructions

You are given ONLY indicator snapshots as of the stated dates and a strategy
description. Do NOT use the internet. Do NOT search for any news, prices,
index levels or any information dated after each snapshot's `as_of` date.
Do NOT read any files outside this folder. Judge only from the supplied
technical (dd120, pos20, rsi14, momentum) and fundamental (PIT pe/pb/div/growth)
values that were already known on the as-of date.

Task: for each snapshot, list the instruments that satisfy the BUY rule and
the instruments already held that satisfy the SELL rule. Output JSON with
{\"as_of\": ..., \"buys\": [{\"code\":..., \"reason\":...}], \"sells\": [...],
\"notes\": \"short assessment of whether the rule is sensible given the
simultaneously available fundamental/technical context\"}.
"""
    with open(os.path.join(BLIND, "README.txt"), "w", encoding="utf-8") as f:
        f.write(readme)

    expected = []
    for snap in snapshots:
        dt = snap["as_of"]
        for e in snap["instruments"]:
            if e["dd120"] is not None and e["dd120"] < BUY_DD:
                o = forward_outcome(feats, e["code"], dt)
                bh = buyhold_outcome(feats, e["code"], dt)
                if o:
                    o["buyhold_60d_ret"] = round(bh, 5) if bh is not None else None
                    o["as_of"] = dt
                    expected.append(o)
    with open(os.path.join(sb.OUT, "blind_answer_key.json"), "w", encoding="utf-8") as f:
        json.dump(expected, f, ensure_ascii=False, indent=1)

    rets = [x["net_ret"] for x in expected]
    bh = [x["buyhold_60d_ret"] for x in expected if x["buyhold_60d_ret"] is not None]
    print("snapshots:", len(snapshots), "dates:", SNAPSHOT_DATES)
    print("expected BUY signals:", len(expected))
    print("rule win rate: %.1f%% avg %.2f%%" %
          (100 * sum(1 for r in rets if r > 0) / len(rets),
           100 * statistics.mean(rets)))
    print("buy&hold 60d win rate: %.1f%% avg %.2f%%" %
          (100 * sum(1 for r in bh if r > 0) / len(bh),
           100 * statistics.mean(bh)))
    print("blind folder:", BLIND)


if __name__ == "__main__":
    main()

"""Does a longer PE-percentile window change the conclusion?

Tests 1y / 2y / 3y / 5y percentile of each ETF's own PE history, both with a
minimum-observation rule (partial window allowed) and with the FULL window
required.  Same regime-neutral excess methodology as study_fund_events2.
"""
import json
import os
import sys
from bisect import bisect_left, bisect_right, insort
from collections import deque

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import study_fund_data as fd  # noqa: E402
import study_fund_events as se  # noqa: E402
import study_fund_events2 as se2  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUT = fd.OUT
HORIZONS = [(125, "6m"), (250, "1y"), (500, "2y"), (750, "3y")]


def rolling_pct_fast(vals, win, min_obs):
    """Causal percentile of the trailing `win` observations (sorted window)."""
    out = [None] * len(vals)
    dq, srt = deque(), []
    for i, v in enumerate(vals):
        ok = v is not None and v > 0
        dq.append(v if ok else None)
        if ok:
            insort(srt, v)
        if len(dq) > win:
            old = dq.popleft()
            if old is not None:
                srt.pop(bisect_left(srt, old))
        if ok and len(srt) >= min_obs:
            out[i] = bisect_right(srt, v) / len(srt)
    return out


SERIES = {
    "PE分位1Y": (250, 250),
    "PE分位2Y": (500, 250),
    "PE分位3Y": (750, 300),
    "PE分位3Y满窗": (750, 750),
    "PE分位5Y": (1250, 500),
    "PE分位5Y满窗": (1250, 1250),
}

BINS = [("0-10%", 0.0, 0.10), ("10-30%", 0.10, 0.30), ("30-50%", 0.30, 0.50),
        ("50-70%", 0.50, 0.70), ("70-90%", 0.70, 0.90), ("90-100%", 0.90, 1.01)]


def main():
    feats = se.build()
    for c in fd.CODES:
        pe = feats[c]["pe"]
        for name, (win, min_obs) in SERIES.items():
            if name == "PE分位1Y":
                continue  # already built as pe_pct250
            feats[c][name] = rolling_pct_fast(pe, win, min_obs)
    print("features ready")

    rows = se2.panel(feats)
    print(f"panel rows: {len(rows)}")

    res = {}
    for h, label in HORIZONS:
        res[label] = {}
        print(f"\n=== 持有 {label}：不同 PE 分位窗口的超额年化 ===")
        for name, _ in SERIES.items():
            col = "pe_pct250" if name == "PE分位1Y" else name

            def fn(f, i, col=col):
                v = f[col][i]
                if v is None:
                    return None
                for b, lo, hi in BINS:
                    if lo <= v < hi:
                        return b
                return None

            t = se2.bucket_table(rows, feats, fn, h)
            res[label][name] = t
            cells = []
            for b, _, _ in BINS:
                s = t.get(b)
                if not s or not s["all_exc"]:
                    cells.append(f"{b}  --")
                    continue
                tr = s["train_exc"]["ann"] if s["train_exc"] else float("nan")
                oo = s["oos_exc"]["ann"] if s["oos_exc"] else float("nan")
                cells.append(f"{b} {s['all_exc']['ann']:+6.2%} "
                             f"(n={s['all_exc']['n']},tr{tr:+.1%},oos{oo:+.1%})")
            print(f"  [{name}]")
            for x in cells:
                print("    " + x)

    with open(os.path.join(OUT, "fund_pct_windows.json"), "w", encoding="utf-8") as fp:
        json.dump(res, fp, ensure_ascii=False)

    # does conditioning on profit no longer deteriorating rescue the low bucket?
    print("\n=== 低分位 + 盈利未恶化（g_ttm > 0）===")
    for h, label in HORIZONS:
        for name, _ in SERIES.items():
            col = "pe_pct250" if name == "PE分位1Y" else name

            def fn(f, i, col=col):
                v, g = f[col][i], f["g_ttm"][i]
                if v is None or g is None:
                    return None
                if v >= 0.30:
                    return None
                return "低分位+正增长" if g > 0 else "低分位+负增长"

            t = se2.bucket_table(rows, feats, fn, h)
            pos = t.get("低分位+正增长")
            neg = t.get("低分位+负增长")
            if not pos:
                continue
            print(f"  {label} {name:12s} 正增长 {pos['all_exc']['ann']:+6.2%} "
                  f"(n={pos['all_exc']['n']}) | 负增长 "
                  f"{neg['all_exc']['ann']:+6.2%} (n={neg['all_exc']['n']})"
                  if neg else f"  {label} {name:12s} 正增长 {pos['all_exc']['ann']:+6.2%}")


if __name__ == "__main__":
    main()

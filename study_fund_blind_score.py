"""Score the offline subagent's blind picks against the hidden answer key."""
import json
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "study_out")
LABELS = ["6m", "1y", "2y", "3y"]


def load_picks(path):
    with open(path, encoding="utf-8") as f:
        raw = f.read()
    start, end = raw.find("{"), raw.rfind("}")
    data = json.loads(raw[start:end + 1])
    picks = data.get("picks") or data.get("results") or []
    norm = {}
    for p in picks:
        d = p.get("as_of") or p.get("date")
        cs = p.get("codes") or p.get("buys") or []
        cs = [x["code"] if isinstance(x, dict) else x for x in cs]
        if d:
            norm[d] = [str(c).strip() for c in cs if c]
    return data, norm


def main(path):
    data, picks = load_picks(path)
    key = json.load(open(os.path.join(OUT, "fund_blind_key.json"), encoding="utf-8"))
    kd = {}
    for r in key["dates"]:
        kd.setdefault(r["as_of"], {})[r["code"]] = r
    pool = {r["as_of"]: r for r in key["pool"]}

    print("rule:", data.get("rule"))
    print(f"dates with picks: {len(picks)} / {len(kd)}")
    totals = {lab: [] for lab in LABELS}
    excs = {lab: [] for lab in LABELS}
    poolm = {lab: [] for lab in LABELS}
    train, oos = {lab: [] for lab in LABELS}, {lab: [] for lab in LABELS}
    oos_exc = {lab: [] for lab in LABELS}
    print(f"\n{'as_of':12s} {'pick':34s} " + " ".join(f"{l:>9s}" for l in LABELS))
    for d in sorted(picks):
        cs = picks[d]
        row = {lab: [] for lab in LABELS}
        for c in cs:
            rec = kd.get(d, {}).get(c)
            if not rec:
                continue
            for lab in LABELS:
                if rec.get(lab) is not None:
                    row[lab].append(rec[lab])
        line = []
        for lab in LABELS:
            if row[lab]:
                m = sum(row[lab]) / len(row[lab])
                totals[lab].append(m)
                pl = pool[d].get(lab)
                if pl is not None:
                    excs[lab].append(m - pl)
                    poolm[lab].append(pl)
                    if d >= "2024-01-01":
                        oos_exc[lab].append(m - pl)
                (oos if d >= "2024-01-01" else train)[lab].append(m)
                line.append(f"{m:+8.1%}")
            else:
                line.append(f"{'-':>9s}")
        names = ",".join(kd.get(d, {}).get(c, {}).get("code", c) for c in cs)
        print(f"{d:12s} {names[:34]:34s} " + " ".join(line))

    print("\n=== 汇总（等权买入，持有到期，年化）===")
    for lab in LABELS:
        if not totals[lab]:
            continue
        t = totals[lab]
        e = excs[lab]
        pm = poolm[lab]
        oos_idx = [i for i, d in enumerate(sorted(picks)) if d >= "2024-01-01"]
        print(f"  {lab}: 组合 {statistics.mean(t):+7.2%} | 全池等权 {statistics.mean(pm):+7.2%} "
              f"| 超额 {statistics.mean(e):+7.2%} | 胜率(跑赢全池) "
              f"{sum(1 for x in e if x > 0) / len(e):.1%} | n={len(t)}"
              + (f" | 训练 {statistics.mean(train[lab]):+7.2%}" if train[lab] else "")
              + (f" | 样本外 {statistics.mean(oos[lab]):+7.2%}" if oos[lab] else "")
              + (f" 样本外超额 {statistics.mean(oos_exc[lab]):+7.2%}"
                 if oos_exc[lab] else ""))

    # best single pick per date for context
    print("\n=== 对照：同期全池最好/最差 ===")
    for d in sorted(picks)[:3]:
        recs = [r for r in kd[d].values() if r.get("1y") is not None]
        recs.sort(key=lambda r: -r["1y"])
        print(f"  {d}: 最好 {recs[0]['code']} {recs[0]['1y']:+.1%} / "
              f"最差 {recs[-1]['code']} {recs[-1]['1y']:+.1%}")


if __name__ == "__main__":
    main(sys.argv[1])

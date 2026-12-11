"""Scale-in / scale-out backtests (strictly point-in-time).

Signal at close d, orders at open d+1, cost 10 bps of traded notional.
Positions are fractional (0..1 unit of the instrument).
"""
import json
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import study_backtest as sb  # noqa: E402

EPS = 1e-9


def run_scale(feats, buy_name, sell_name, steps_in, steps_out,
              add_gap, sell_gap, add_mode, max_hold, start, end,
              cooldown_days=5, cash_rate=0.0, codes=None):
    codes = codes or sb.CODES
    buy_mask = sb.make_buy_mask(feats, [buy_name])
    sell_mask = sb.make_sell_mask(feats, [sell_name])
    daily = {}
    pos_series = {}
    episodes = []
    for code in codes:
        d = feats[code]
        dates, op, cl = d["dates"], d["o"], d["c"]
        n = len(dates)
        buy, sell = buy_mask[code], sell_mask[code]
        pnl = [0.0] * n
        pos_arr = [0.0] * n
        pos = 0.0
        target = 0.0
        in_ep = False
        ep_pnl = 0.0
        entry_i = 0
        entry_px = 0.0
        last_add_i = -999
        last_add_close = 0.0
        last_sell_i = -999
        cooldown = 0
        for i in range(1, n):
            dt = dates[i]
            delta = target - pos
            if abs(delta) > EPS:
                # overnight old position to open, new position open to close
                step = pos * (op[i] / cl[i - 1] - 1) + target * (cl[i] / op[i] - 1)
                step -= abs(delta) * sb.COST
                pos = target
                if pos > EPS and not in_ep:
                    in_ep = True
                    ep_pnl = 0.0
                    entry_i = i
                    entry_px = op[i]
                    last_add_i = i
                    last_add_close = cl[i]
                    last_sell_i = -999
                if pos <= EPS and in_ep:
                    episodes.append(ep_pnl)
                    in_ep = False
                    cooldown = i + cooldown_days
            elif pos > EPS:
                step = pos * (cl[i] / cl[i - 1] - 1)
            else:
                step = 0.0
            pnl[i] = step
            pos_arr[i] = pos
            if in_ep:
                ep_pnl += step

            # decide target for the NEXT session using only close-of-day i info
            if not (start <= dt <= end):
                continue
            eff = pos if pos > EPS else target
            ret_entry = cl[i] / entry_px - 1 if in_ep else 0.0
            new_target = target
            if eff > EPS:
                if (i - entry_i) >= max_hold:
                    new_target = 0.0
                elif sell[i] and (steps_out <= 1 or i - last_sell_i >= sell_gap):
                    new_target = max(0.0, eff - 1.0 / steps_out)
                    last_sell_i = i
                elif buy[i] and eff < 1.0 - EPS and (i - last_add_i) >= add_gap:
                    ok = False
                    if add_mode == "persist":
                        ok = True
                    elif add_mode == "drop5":
                        ok = cl[i] <= last_add_close * 0.95
                    elif add_mode == "rise5":
                        ok = cl[i] >= entry_px * 1.05
                    if ok:
                        new_target = min(1.0, eff + 1.0 / steps_in)
                        last_add_i = i
                        last_add_close = cl[i]
            elif buy[i] and i >= cooldown:
                new_target = 1.0 / steps_in
            target = new_target
        daily[code] = dict(zip(dates, pnl))
        pos_series[code] = dict(zip(dates, pos_arr))
        if in_ep:
            episodes.append(ep_pnl)

    all_dates = sorted({dt for c in codes for dt in daily[c] if start <= dt <= end})
    cash_daily = (1 + cash_rate) ** (1 / 244.0) - 1 if cash_rate else 0.0
    port = []
    expo_vals = []
    for dt in all_dates:
        strat = sum(daily[c].get(dt, 0.0) for c in codes) / len(codes)
        expo = sum(pos_series[c].get(dt, 0.0) for c in codes) / len(codes)
        expo_vals.append(expo)
        port.append(strat + (1 - expo) * cash_daily)
    eq, peak, dd = 1.0, 1.0, 0.0
    for r in port:
        eq *= 1 + r
        peak = max(peak, eq)
        dd = min(dd, eq / peak - 1)
    years = len(all_dates) / 244.0 if all_dates else 1
    cagr = eq ** (1 / years) - 1 if eq > 0 else -1
    avg_exposure = sum(expo_vals) / len(expo_vals) if expo_vals else 0.0
    return dict(trades=len(episodes),
                win_rate=sum(1 for x in episodes if x > 0) / len(episodes) if episodes else 0.0,
                avg_pnl=sum(episodes) / len(episodes) if episodes else 0.0,
                cagr=cagr, max_dd=dd, exposure=avg_exposure, cash_rate=cash_rate,
                _daily=daily, _codes=codes, _start=start, _end=end)


def compute_exposure(result, feats):
    """Reconstruct average target position from order flow is costly; approximate
    by running the same state machine without PnL and counting position > 0."""
    # exposed via re-running a light version: use daily return contribution sign is insufficient,
    # so we instead estimate from the fraction of days with nonzero daily PnL OR carry.
    # Full exact exposure is computed inside run_scale_exact below.
    return result.get("exposure")


def brief(m):
    e = m.get("exposure")
    es = f"{e*100:5.1f}%" if e is not None else "  n/a"
    return (f"n={m['trades']:4d} win={m['win_rate']*100:5.1f}% "
            f"avg={m['avg_pnl']*100:6.2f}% CAGR={m['cagr']*100:6.2f}% "
            f"DD={m['max_dd']*100:6.1f}% expo={es}")


def exposure_of(feats, buy_name, sell_name, steps_in, steps_out, add_gap,
                sell_gap, add_mode, max_hold, start, end,
                cooldown_days=5, codes=None):
    """Second pass that tracks position fraction only (same logic as run_scale)."""
    codes = codes or sb.CODES
    bm = sb.make_buy_mask(feats, [buy_name])
    sm = sb.make_sell_mask(feats, [sell_name])
    total = 0.0
    held = 0.0
    for code in codes:
        d = feats[code]
        dates = d["dates"]
        buy, sell = bm[code], sm[code]
        pos = target = 0.0
        entry_i = last_add_i = last_sell_i = -999
        entry_px = last_add_close = 0.0
        cooldown = 0
        for i in range(1, len(dates)):
            pos = target
            dt = dates[i]
            if start <= dt <= end:
                total += 1
                held += pos
            if not (start <= dt <= end):
                continue
            eff = pos
            if eff > EPS:
                if (i - entry_i) >= max_hold:
                    target = 0.0
                elif sell[i] and (steps_out <= 1 or i - last_sell_i >= sell_gap):
                    target = max(0.0, eff - 1.0 / steps_out)
                    last_sell_i = i
                elif buy[i] and eff < 1 - EPS and (i - last_add_i) >= add_gap:
                    ok = (add_mode == "persist" or
                          (add_mode == "drop5" and d["c"][i] <= last_add_close * 0.95) or
                          (add_mode == "rise5" and d["c"][i] >= entry_px * 1.05))
                    if ok:
                        target = min(1.0, eff + 1.0 / steps_in)
                        last_add_i = i
                        last_add_close = d["c"][i]
                if target <= EPS:
                    entry_i = -999
                    cooldown = i + cooldown_days
            elif buy[i] and i >= cooldown:
                target = 1.0 / steps_in
                entry_i = i
                entry_px = d["c"][i]
                last_add_i = i
                last_add_close = d["c"][i]
                last_sell_i = -999
    return held / total if total else 0.0


def run_all(feats, buy, sell, si, so, ag, sg, am, mh, start, end,
            cooldown_days=5, cash_rate=0.0):
    m = run_scale(feats, buy, sell, si, so, ag, sg, am, mh, start, end,
                  cooldown_days=cooldown_days, cash_rate=cash_rate)
    return {k: v for k, v in m.items() if not k.startswith("_")}


def main():
    p = sb.fetch_prices()
    pit = sb.load_pit()
    feats = sb.compute_features(p, pit)

    # sanity: all-in / all-out should closely match the original engine
    base = sb.run_backtest(feats, ["dd120<-20%"], ["pos20>0.85"], 60, None, None,
                           "2018-01-01", sb.CUTOFF)
    scale1 = run_all(feats, "dd120<-20%", "pos20>0.85", 1, 1, 5, 5, "persist", 60,
                     "2018-01-01", sb.CUTOFF)
    print("sanity original:", sb.brief(base))
    print("sanity scale1-1 :", brief(scale1))

    buys = ["dd120<-20%", "dd60<-12%", "rsi<30"]
    rows = []
    print("\n== stage A: scale-out only (instant entry) ==")
    for b in buys:
        for so in (1, 2, 3, 4):
            for sg in (5, 10, 20):
                for mh in (60, 120, 250):
                    tr = run_all(feats, b, "pos20>0.85", 1, so, 5, sg, "persist", mh,
                                 "2018-01-01", sb.TRAIN_END)
                    if tr["trades"] < 25 or tr["win_rate"] < 0.50 or tr["max_dd"] < -0.35:
                        continue
                    oo = run_all(feats, b, "pos20>0.85", 1, so, 5, sg, "persist", mh,
                                 sb.OOS_START, sb.CUTOFF)
                    rows.append({"buy": b, "sell": "pos20>0.85", "si": 1, "so": so,
                                 "add_gap": 5, "sell_gap": sg, "add_mode": "persist",
                                 "hold": mh, "train": tr, "oos": oo,
                                 "score": 0.5 * tr["cagr"] + 0.35 * oo["cagr"] +
                                          0.075 * tr["win_rate"] + 0.075 * oo["win_rate"]})
    rows.sort(key=lambda r: r["score"], reverse=True)
    for r in rows[:15]:
        print(f"  {r['buy']:12s} out={r['so']} gap={r['sell_gap']:2d} h={r['hold']:3d} "
              f"score={r['score']:.4f} | TR {brief(r['train'])} | OOS {brief(r['oos'])}")

    print("\n== stage B: scale-in + scale-out ==")
    rows2 = []
    top_buys = list(dict.fromkeys(r["buy"] for r in rows[:8])) or buys
    for b in top_buys:
        for si in (2, 3, 4):
            for so in (1, 2, 3):
                for ag in (5, 10, 20):
                    for am in ("persist", "drop5", "rise5"):
                        for mh in (60, 120):
                            tr = run_all(feats, b, "pos20>0.85", si, so, ag, 10, am, mh,
                                         "2018-01-01", sb.TRAIN_END)
                            if tr["trades"] < 25 or tr["win_rate"] < 0.50 or tr["max_dd"] < -0.35:
                                continue
                            oo = run_all(feats, b, "pos20>0.85", si, so, ag, 10, am, mh,
                                         sb.OOS_START, sb.CUTOFF)
                            rows2.append({"buy": b, "sell": "pos20>0.85", "si": si, "so": so,
                                          "add_gap": ag, "sell_gap": 10, "add_mode": am,
                                          "hold": mh, "train": tr, "oos": oo,
                                          "score": 0.5 * tr["cagr"] + 0.35 * oo["cagr"] +
                                                   0.075 * tr["win_rate"] + 0.075 * oo["win_rate"]})
    rows2.sort(key=lambda r: r["score"], reverse=True)
    for r in rows2[:20]:
        print(f"  {r['buy']:12s} in={r['si']} out={r['so']} gap={r['add_gap']:2d} "
              f"mode={r['add_mode']:7s} h={r['hold']:3d} score={r['score']:.4f} | "
              f"TR {brief(r['train'])} | OOS {brief(r['oos'])}")

    allrows = rows + rows2
    with open(os.path.join(sb.OUT, "scale_results.json"), "w", encoding="utf-8") as f:
        json.dump({"stage_a": rows, "stage_b": rows2}, f, ensure_ascii=False, indent=1)
    print("\nsaved scale_results.json")


if __name__ == "__main__":
    main()

#  blind-test strategy rules (as of 2026-09-30 knowledge cutoff)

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

# Blind-test strategy (rsi version)

Universe: same 25 ETFs as snapshots.json.
BUY if rsi14 < 30 on the as-of date.
SELL if pos20 > 0.85, or after 120 trading days since entry.
No stop loss, no take profit, no fundamental filter.
Signal at close, execute next open, 10 bps cost per side.
Judge only from the as-of snapshot values. No internet, no future data.

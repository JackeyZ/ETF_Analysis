# Blind validation instructions

You are given ONLY indicator snapshots as of the stated dates and a strategy
description. Do NOT use the internet. Do NOT search for any news, prices,
index levels or any information dated after each snapshot's `as_of` date.
Do NOT read any files outside this folder. Judge only from the supplied
technical (dd120, pos20, rsi14, momentum) and fundamental (PIT pe/pb/div/growth)
values that were already known on the as-of date.

Task: for each snapshot, list the instruments that satisfy the BUY rule and
the instruments already held that satisfy the SELL rule. Output JSON with
{"as_of": ..., "buys": [{"code":..., "reason":...}], "sells": [...],
"notes": "short assessment of whether the rule is sensible given the
simultaneously available fundamental/technical context"}.

READ ONLY FILES IN THIS FOLDER.
NO INTERNET. NO WEB SEARCH. NO NEWS. NO DATA AFTER each snapshot's as_of.
Do not read files outside this folder.

Task: for every as_of in snapshots.json, apply strategy.md using ONLY the
values in that snapshot. Track a hypothetical portfolio (start cash=1.0,
max 4 names). For each date output:
  {"as_of":"...", "buys":[{"code":"...","reason":"rsi=.. adx=.."}],
   "sells":[{"code":"...","reason":"pos20=.."}],
   "holdings_after":["..."], "notes":"short assessment"}
Return ONE JSON object {"results":[...], "overall":"..."} in your final answer.
Do not use future prices, future news, or the answer key.

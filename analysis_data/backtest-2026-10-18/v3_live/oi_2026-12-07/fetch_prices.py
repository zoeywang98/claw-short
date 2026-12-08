"""Daily RTH bars (open, close) for the watchlist + SPY through today, UW ohlc/1d, regular-session rows only."""
import json, sys
sys.path.insert(0, "/Users/yuwang/.openclaw/workspace-claw-short/uw_short_fetch")
from uwsf.client import UWClient, load_token
from uwsf.watchlist import WATCHLIST, tickers_of
c = UWClient(load_token(), timeout=20.0, retries=2, min_interval=0.4)
out = {}
for T in tickers_of(WATCHLIST) + ["SPY"]:
    rows = c.get(f"/api/stock/{T}/ohlc/1d", {"timeframe": "1Y"}).body
    rows = rows.get("data") if isinstance(rows, dict) else rows
    bars = {}
    for x in rows or []:
        if x.get("market_time") != "r":
            continue
        d = (x.get("date") or x.get("start_time") or "")[:10]
        bars[d] = [float(x["open"]), float(x["close"])]
    out[T] = dict(sorted(bars.items()))
    print(T, len(out[T]), min(out[T]), max(out[T]))
json.dump(out, open("prices_1y.json", "w"))

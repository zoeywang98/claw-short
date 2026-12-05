"""Replay every short under the current holding rule (holding.py: entry at a ✅ 做空 close, exit at the first close
above the entry-day 2D centroid or after MAX_DAYS sessions), 10-16 .. 12-03 closes, open ones marked at live price."""
import json, os, sys, datetime
WS = "/Users/yuwang/.openclaw/workspace-claw-short"
sys.path.insert(0, os.path.join(WS, "daily_short")); sys.path.insert(0, os.path.join(WS, "uw_short_fetch"))
import holding as H
from uwsf.client import UWClient, load_token
from uwsf import watchlist

LAST = "2026-12-03"; TODAY = "2026-12-04"
names = [t for g in watchlist.WATCHLIST.values() for t in g["tickers"]]
c = UWClient(load_token())
r = c.get("/api/screener/stocks", {"ticker": ",".join(names + ["SPY", "QQQ"]), "limit": 100})
live = {x["ticker"]: float(x["close"]) for x in r.body.get("data", [])}
qt = max(int(x.get("quote_time") or 0) for x in r.body.get("data", []))
print("live quote time", datetime.datetime.fromtimestamp(qt / 1000).strftime("%H:%M"))

def closes_of(T):
    brief = json.load(open(os.path.join(WS, "analysis_data", LAST, f"{T}.json")))
    cl = H._closes(T, "", LAST, brief)
    cl = {d: v for d, v in cl.items() if d <= LAST}
    if T in live:
        cl[TODAY] = live[T]
    return cl

def bench(t):
    rows = c.get(f"/api/stock/{t}/ohlc/1d", {"limit": 200}).body.get("data", [])
    out = {x["date"]: float(x["close"]) for x in rows if x.get("market_time") == "r"}
    out[TODAY] = live[t]
    return out

allc = {T: closes_of(T) for T in names}
spy, qqq = bench("SPY"), bench("QQQ")
trades = []
for T in names:
    cl = allc[T]; days = sorted(cl); active = None
    for d in days:
        if d < H.FIRST:
            continue
        if active:
            held = days.index(d) - days.index(active["entry_date"])
            if cl[d] > active["stop"] or held >= H.MAX_DAYS:
                why = "站回失效位" if cl[d] > active["stop"] else f"满{H.MAX_DAYS}天"
                trades.append({**active, "T": T, "exit_date": d, "exit": cl[d], "why": why, "held": held})
                active = None
        if not active and d <= LAST:
            active = H._entry(d, "", T)
    if active:
        held = days.index(TODAY) - days.index(active["entry_date"])
        trades.append({**active, "T": T, "exit_date": TODAY, "exit": cl[TODAY], "why": "持有中", "held": held})

def board_ret(a, b):
    rs = [allc[T][b] / allc[T][a] - 1 for T in names if a in allc[T] and b in allc[T]]
    return sum(rs) / len(rs), len(rs)

for t in trades:
    t["pnl"] = 1 - t["exit"] / t["entry_close"]           # short P&L
    br, n = board_ret(t["entry_date"], t["exit_date"])
    t["board"] = br; t["board_n"] = n
    t["qqq"] = qqq[t["exit_date"]] / qqq[t["entry_date"]] - 1 if t["entry_date"] in qqq else None
    t["spy"] = spy[t["exit_date"]] / spy[t["entry_date"]] - 1 if t["entry_date"] in spy else None
    t["excess"] = t["pnl"] + t["board"]                    # short P&L minus what shorting the board would have made
json.dump(trades, open("/Users/yuwang/.openclaw/workspace-claw-short/analysis_data/backtest-2026-10-18/v3_live/pnl_trades_2026-12-04.json", "w"), ensure_ascii=False, indent=1)
for t in sorted(trades, key=lambda x: (x["entry_date"], x["T"])):
    print(f'{t["T"]:5s} {t["entry_date"]} r{t["rules"]:6s} {t["entry_close"]:8.2f} → {t["exit_date"]} {t["exit"]:8.2f} '
          f'{t["why"]:6s} {t["held"]:2d}d  pnl {t["pnl"]*100:+6.1f}%  board {t["board"]*100:+6.1f}%  '
          f'qqq {(t["qqq"] or 0)*100:+5.1f}%  excess {t["excess"]*100:+6.1f}')

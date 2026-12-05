import json
T = json.load(open("/Users/yuwang/.openclaw/workspace-claw-short/analysis_data/backtest-2026-10-18/v3_live/pnl_trades_2026-12-04.json"))
def st(ts, label):
    if not ts: print(label, "n=0"); return
    n = len(ts); w = sum(t["pnl"] > 0 for t in ts)
    avg = sum(t["pnl"] for t in ts) / n * 100; tot = sum(t["pnl"] for t in ts) * 100
    ex = sum(t["excess"] for t in ts) / n * 100; exw = sum(t["excess"] > 0 for t in ts)
    b = sum(-t["board"] for t in ts) / n * 100
    q = sum(-(t["qqq"] or 0) for t in ts) / n * 100
    print(f"{label:34s} n={n:2d} win {w:2d} ({w/n*100:3.0f}%) avg {avg:+5.1f}% sum {tot:+6.1f}pt | short-board avg {b:+5.1f}% short-QQQ {q:+5.1f}% | excess avg {ex:+5.1f} beat {exw}/{n}")
closed = [t for t in T if t["why"] != "持有中"]
opened = [t for t in T if t["why"] == "持有中"]
st(T, "ALL since 10-16")
st(closed, "  closed")
st(opened, "  open (live 13:57)")
st([t for t in T if t["why"] == "站回失效位"], "  exit=站回失效位")
st([t for t in T if t["why"].startswith("满")], "  exit=满21天")
print()
for a, b, lab in [("2026-10-16","2026-10-27","entries 10-16..10-27"),("2026-10-28","2026-10-30","entries 10-28..10-30"),
                  ("2026-11-02","2026-11-19","entries 11-02..11-19"),("2026-11-20","2026-12-03","entries 11-20..12-03"),
                  ("2026-11-02","2026-12-03","entries 11-02..12-03 (last month)")]:
    st([t for t in T if a <= t["entry_date"] <= b], lab)
print()
# realized P&L by exit week
import datetime
def wk(d): 
    x = datetime.date.fromisoformat(d); return (x - datetime.timedelta(days=x.weekday())).isoformat()
for k in sorted({wk(t["exit_date"]) for t in T}):
    st([t for t in T if wk(t["exit_date"]) == k and t["why"] != "持有中"], f"closed in week of {k}")
print()
last = [t for t in T if t["entry_date"] >= "2026-11-02"]
print("last month detail:")
for t in sorted(last, key=lambda x: x["pnl"]):
    print(f'  {t["T"]:5s} {t["entry_date"][5:]}→{t["exit_date"][5:]} {t["why"]:6s} {t["held"]:2d}d {t["pnl"]*100:+6.1f}%  board {t["board"]*100:+5.1f}%  ex {t["excess"]*100:+6.1f}')

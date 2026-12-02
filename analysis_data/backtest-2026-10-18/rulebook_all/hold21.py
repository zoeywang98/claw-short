import sys, os, io, json, glob, re, contextlib, statistics as st
RB = '/Users/yuwang/.openclaw/workspace-claw-short/analysis_data/backtest-2026-10-18/rulebook_all'
WS = '/Users/yuwang/.openclaw/workspace-claw-short'
sys.path.insert(0, RB)
with contextlib.redirect_stdout(io.StringIO()):
    import rules as B
    import v3_split as V
# extend closes past 10/26 with the closing-scan briefs' daily bars (exact-date dirs only, no intraday/premarket)
ext = {}
for p in sorted(glob.glob(f'{WS}/analysis_data/2026-*')):
    D = os.path.basename(p)
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', D) or D < '2026-10-16': continue
    for T in B.WL:
        f = f'{p}/{T}.json'
        if not os.path.exists(f): continue
        for bar in (json.load(open(f)).get('price') or {}).get('last_22_bars') or []:
            if bar and bar[0] <= D: ext.setdefault(bar[0], {})[T] = bar[4]
last = B.DAYS[-1]
chk = [(T, d, B.R[(T, d)]['close'], c) for d, m in ext.items() if d <= last for T, c in m.items()
       if (T, d) in B.R and abs(B.R[(T, d)]['close'] - c) > 0.02 * c]
new_days = sorted(d for d in ext if d > last)
for d in new_days:
    B.IDX[d] = len(B.DAYS); B.DAYS.append(d)
    for T, c in ext[d].items(): B.R[(T, d)] = {'date': d, 'close': c}
K = (5, 10, 21)
for d in B.DAYS:
    for k in K:
        v = [x for x in (B.fwd(T, d, k) for T in B.WL) if x is not None]
        B.AVG[(d, k)] = sum(v) / len(v) if len(v) >= 15 else None
def seg(T, d, a, b):   # return from day a to day b after the call
    ca, cb = B.close(T, d, a), B.close(T, d, b)
    return cb / ca - 1 if ca and cb else None
SAVG = {}
def segavg(d, a, b):
    if (d, a, b) not in SAVG:
        v = [x for x in (seg(T, d, a, b) for T in B.WL) if x is not None]
        SAVG[(d, a, b)] = sum(v) / len(v) if len(v) >= 15 else None
    return SAVG[(d, a, b)]
def S(ev, a, b):
    v = []
    for T, d in ev:
        x, m = seg(T, d, a, b), segavg(d, a, b)
        if x is None or m is None: continue
        v.append((x, x - m))
    if not v: return '   -'
    return f"跑输{sum(1 for x in v if x[1] < 0)/len(v)*100:3.0f}% 跌{sum(1 for x in v if x[0] < 0)/len(v)*100:3.0f}% 超额{st.mean(x[1] for x in v)*100:+5.1f} n{len(v):3d}"
print('closes extended to', B.DAYS[-1], '| new days', len(new_days), '| mismatches >2% vs features:', len(chk), chk[:3])
TESTS = [('任一规则(v3)', V.anyr), ('规则1', V.r1), ('规则2', V.r2), ('规则3', V.r3), ('规则4', V.r4), ('<2D 单看', lambda T, d, r: V.below(r)),
         ('全部票', lambda T, d, r: True)]
for lab, lo, hi in (('7/22-9/24', B.FIRST, '2026-09-24'), ('9/25-10/26', '2026-09-25', '2026-12-31')):
    print(f'== {lab}')
    for name, fn in TESTS:
        ev = V.ev(fn, lo, hi)
        print(f'{name:10s} | 0→5 {S(ev,0,5)} | 0→10 {S(ev,0,10)} | 0→21 {S(ev,0,21)} | 10→21 {S(ev,10,21)}')

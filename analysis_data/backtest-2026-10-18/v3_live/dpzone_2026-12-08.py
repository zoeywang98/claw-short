# One-off (ZZ 2026-12-08 15:35 "回测'符合：放量但跌不下去'的胜率"): every 暗池区间盯 吸筹 alert since the job
# started (daily_short/dpzone/log_<D>.txt + state_<D>.json, 11/11-12/08), scored by price afterwards (no stops),
# same parsing as dpzone_2026-11-27.py.
#   "对" (win) = price higher later. From the alert price: to that day's close / 1D / 3D / 5D closes.
#   From that day's close: 1D / 3D / 5D raw, minus the equal-weight watchlist average ("板块") and minus SPY.
#   Control = the same watched 吸筹 zones on days they did not turn 符合 (status at the day's last run).
#   One alert per zone per day (the first 符合 of the day). "每段第一次" = a ticker's first 符合 within 5 sessions.
# Closes: UW ohlc/1d regular-session rows ('r'), cached in closes_2026-12-08.json (--refetch to refresh after 16:00).
import json, os, re, statistics as st, sys
from collections import defaultdict
WS = '/Users/yuwang/.openclaw/workspace-claw-short'
sys.path.insert(0, f'{WS}/uw_short_fetch')
DZ = f'{WS}/daily_short/dpzone'
HERE = os.path.dirname(os.path.abspath(__file__))
CL = f'{HERE}/closes_2026-12-08.json'

states = {re.search(r'(\d{4}-\d{2}-\d{2})', f).group(1): json.load(open(f'{DZ}/{f}'))
          for f in sorted(os.listdir(DZ)) if re.fullmatch(r'state_\d{4}-\d{2}-\d{2}\.json', f)}
ZT = sorted({k.split('|')[0] for s in states.values() for k in list(s.get('tallies', {})) + s.get('alerted', [])})
from uwsf.watchlist import WATCHLIST, tickers_of   # noqa: E402
BOARD = sorted(tickers_of(WATCHLIST))
if '--refetch' in sys.argv or not os.path.exists(CL):
    from uwsf.client import UWClient, load_token
    c = UWClient(load_token())
    X = {}
    for T in sorted(set(ZT) | set(BOARD) | {'SPY'}):
        body = c.get(f'/api/stock/{T}/ohlc/1d', {'timeframe': '1Y'}).body
        rows = body.get('data') if isinstance(body, dict) else body
        X[T] = {r['date']: float(r['close']) for r in rows or [] if r.get('market_time') == 'r' and r.get('date')}
    json.dump(X, open(CL, 'w'))
X = json.load(open(CL))
BOARD = [T for T in BOARD if T in X and X[T]]
days = sorted(set.intersection(*[set(X[T]) for T in BOARD + ['SPY']]))
UNTIL = next((a.split('=', 1)[1] for a in sys.argv if a.startswith('--until=')), '9999')   # drop a still-open session
days = [d for d in days if '2026-10-01' <= d <= UNTIL]
idx = {d: i for i, d in enumerate(days)}; last = days[-1]
def at(d, k):
    j = idx[d] + k
    return days[j] if j < len(days) else None
def ret(T, d, e):
    return X[T][e] / X[T][d] - 1
def board(d, e):
    return st.mean(ret(U, d, e) for U in BOARD)

ENT = re.compile(r'^(\S+) (\d+)/(\d+)(?: px ([\d.]+) (.+?))?(?: no bars)?$')
ev = []
for D, s in states.items():
    if D not in idx or not os.path.exists(f'{DZ}/log_{D}.txt'):
        continue
    keys = list(s.get('tallies', {}))
    for k in s.get('alerted', []):
        if k not in keys: keys.append(k)
    tick = defaultdict(list)
    for k in keys: tick[k.split('|')[0]].append(k)
    Z = {k: {'first': None, 'lastwhy': None} for k in keys}
    for line in open(f'{DZ}/log_{D}.txt'):
        line = re.sub(r'(\s*\([^()]*\))+\s*$', '', line.strip())
        mt = re.match(r'^(\d\d:\d\d) (.*)$', line)
        if not mt or mt.group(1) >= '16:00':
            continue
        t, parts = mt.group(1), mt.group(2).split(' · ')
        for i, p in enumerate(parts):
            e = ENT.match(p.strip())
            if not e or e.group(4) is None:
                continue
            T, px, why = e.group(1), float(e.group(4)), e.group(5).strip()
            tk = list(s.get('tallies', {}))
            if len(parts) == len(tk) and tk[i].split('|')[0] == T:
                k = tk[i]
            elif len(tick.get(T, [])) == 1:
                k = tick[T][0]
            else:
                continue
            if k not in Z:
                continue
            if why.startswith('符合') and Z[k]['first'] is None:
                Z[k]['first'] = (t, px)
            Z[k]['lastwhy'] = why
    for k, z in Z.items():
        T, rng, kind = k.split('|')[:3]
        if T not in X or D not in X[T] or z['lastwhy'] is None:
            continue
        ok = z['first'] is not None or k in s.get('alerted', [])
        px = z['first'][1] if z['first'] else None
        r = {'D': D, 'T': T, 'zone': rng, 'kind': kind, 'auto': k.endswith('|auto'), 'ok': ok, 'px': px,
             't': z['first'][0] if z['first'] else None, 'lastwhy': re.sub(r' [\d.]+$', '', z['lastwhy'])}
        for h in (1, 3, 5):
            e = at(D, h)
            r[h] = None if e is None or e not in X[T] else (ret(T, D, e), ret(T, D, e) - board(D, e), ret(T, D, e) - ret('SPY', D, e))
            r[f'a{h}'] = (X[T][e] / px - 1) if (px and e and e in X[T]) else None
        r['a0'] = X[T][D] / px - 1 if px else None
        ev.append(r)

def first_only(E):
    out, seen = [], {}
    for r in sorted(E, key=lambda r: (r['D'], r['T'])):
        p = seen.get(r['T'])
        if p is None or idx[r['D']] - idx[p] > 5:
            out.append(r); seen[r['T']] = r['D']
    return out
def pct(a, b):
    return f'{a}/{b} {a / b * 100:.0f}%' if b else '-'
def show(lab, E, from_alert=True):
    out = []
    if from_alert:
        for h in (0, 1, 3, 5):
            v = [r[f'a{h}'] for r in E if r[f'a{h}'] is not None]
            out.append(f"{'当天收盘' if h == 0 else f'{h}D'} 涨 {pct(sum(x > 0 for x in v), len(v))} 均 {st.mean(v) * 100:+.1f}%" if v else f'{h}D -')
    for h in (1, 3, 5):
        v = [r[h] for r in E if r[h] is not None]
        if v:
            out.append(f"收盘起{h}D 涨 {pct(sum(x[0] > 0 for x in v), len(v))} 跑赢板块 {pct(sum(x[1] > 0 for x in v), len(v))} "
                       f"超额 {st.mean(x[1] for x in v) * 100:+.1f} 跑赢SPY {pct(sum(x[2] > 0 for x in v), len(v))}")
        else:
            out.append(f'收盘起{h}D -')
    print(f'{lab:22s} n={len(E):3d} | ' + ' | '.join(out))

acc = [r for r in ev if r['kind'] == 'accum']
okA = [r for r in acc if r['ok']]
print(f'closes to {last}; board = {len(BOARD)} watchlist names equal weight; SPY too; zone-days {len(ev)} (吸筹 {len(acc)})')
print('== 吸筹「符合：放量但跌不下去」')
show('全部', okA)
show('每段第一次(5天内)', first_only(okA))
show('手设区间', [r for r in okA if not r['auto']])
show('自动区间', [r for r in okA if r['auto']])
show('11月', [r for r in okA if r['D'] < '2026-12-01'])
show('12月', [r for r in okA if r['D'] >= '2026-12-01'])
print('-- 对照：同样在盯的吸筹区间、当天没符合（从当天收盘起）')
nok = [r for r in acc if not r['ok']]
show('没符合 全部', nok, from_alert=False)
for w in sorted({r['lastwhy'][:10] for r in nok}):
    show(f'没符合·{w}', [r for r in nok if r['lastwhy'][:10] == w], from_alert=False)
print('-- 板块本身（同一段日子，25 只每天都算）')
for h in (1, 3, 5):
    v = [ret(U, d, at(d, h)) for d in days if d >= min(states) and at(d, h) for U in BOARD]
    s = [ret('SPY', d, at(d, h)) for d in days if d >= min(states) and at(d, h)]
    print(f'  {h}D: 个股涨 {pct(sum(x > 0 for x in v), len(v))}，SPY 涨 {pct(sum(x > 0 for x in s), len(s))}')
dist = [r for r in ev if r['kind'] == 'dist' and r['ok']]
if dist:
    print('== 派发「符合：放量但涨不上去」（对照用，"涨"=错）')
    show('全部', dist)
print('-- 逐次（吸筹符合）')
f = lambda x: '   -  ' if x is None else f'{x * 100:+5.1f}%'
for r in sorted(okA, key=lambda r: (r['D'], r['T'])):
    b1 = f"{r[1][1] * 100:+5.1f}" if r[1] else '   - '
    print(f"  {r['D'][5:]} {r['t'] or '?':5s} {r['T']:5s} {r['zone']:13s} {'自动' if r['auto'] else '手设'} 提醒价 {r['px'] or 0:8.2f} | "
          f"当天收盘 {f(r['a0'])} 1D {f(r['a1'])} 3D {f(r['a3'])} 5D {f(r['a5'])} | 收盘起1D超额 {b1}")

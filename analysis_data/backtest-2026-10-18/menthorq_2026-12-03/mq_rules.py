#!/usr/bin/env python3
"""v3 rules 1 and 2 with MenthorQ inputs vs the UW inputs they were fit on (ZZ 2026-12-03: "以后gex dex vex用menthorq取的"
→ "你回测看看").

Panel: rulebook_all/features.json (7/16-10/26, /private/tmp/bt_all/features.json) extended to 12/02 with the closing-scan
briefs (analysis_data/<D>/<T>.json, exact-date dirs only): close, 2D centroid, UW vol flip, UW net gamma, SI, SVR (by
market date), DTC (+ last three), IV30 / RV21 (by date), IV rank. Closes for forward returns from the briefs' daily bars.
MenthorQ (mq_hist/<T>.json from fetch_mq.py): net GEX per close back to 2025-09; HVL only for the last 30 sessions
(10/21-12/02, MenthorQ's limit), so rule 1 with HVL can only be scored from 10/21. NVT and CRVS have no MenthorQ data.

Scoring as everywhere in this backtest (rules.stats): close-to-close 3 / 5 sessions after the signal day, 'lag' = return
below the equal-weight average of the 23 names; 'fell' = raw return < 0; t = by-date clustered t of the excess.
"""
import collections, contextlib, glob, io, json, math, os, re, statistics as st, sys

RB = '/Users/yuwang/.openclaw/workspace-claw-short/analysis_data/backtest-2026-10-18/rulebook_all'
WS = '/Users/yuwang/.openclaw/workspace-claw-short'
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, RB)
with contextlib.redirect_stdout(io.StringIO()):
    import rules as B
    import v3_split as V

# ---------------------------------------------------------------- 1. extend the panel with the closing-scan briefs
def last_at(series, D, i_val=1):
    """[date, value, ...] rows: the value on D, else the latest before D."""
    best = None
    for x in series or []:
        if x and x[0] <= D and (best is None or x[0] >= best[0]):
            best = x
    return best[i_val] if best else None

briefs = {}
for p in sorted(glob.glob(f'{WS}/analysis_data/2026-*')):
    D = os.path.basename(p)
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', D) or D < '2026-10-16':
        continue
    for T in B.WL:
        f = f'{p}/{T}.json'
        if os.path.exists(f):
            briefs[(T, D)] = json.load(open(f))

closes, svr = {}, collections.defaultdict(dict)
for (T, D), b in briefs.items():
    for bar in (b.get('price') or {}).get('last_22_bars') or []:
        if bar and bar[0] <= D:
            closes[(T, bar[0])] = bar[4]
    for x in (b.get('short_volume') or {}).get('ratio_20d') or []:
        if x.get('market_date') and x.get('short_volume_ratio') is not None:
            svr[T][x['market_date']] = x['short_volume_ratio']

last = B.DAYS[-1]
chk = [(T, d) for (T, d), c in closes.items() if d <= last and (T, d) in B.R and abs(B.R[(T, d)]['close'] - c) > 0.02 * c]
new_days = sorted({d for (_, d) in closes if d > last})
for d in new_days:
    B.IDX[d] = len(B.DAYS)
    B.DAYS.append(d)
added = 0
for d in new_days:
    for T in B.WL:
        b = briefs.get((T, d))
        if b is None:
            if (T, d) in closes:
                B.R[(T, d)] = {'date': d, 'close': closes[(T, d)]}
            continue
        si = (b.get('short_interest') or {})
        ser = sorted((si.get('series') or []), key=lambda x: x.get('market_date') or '')
        ivrv = b.get('iv_rv') or {}
        r = {'date': d, 'close': ((b.get('price') or {}).get('derived') or {}).get('close') or closes.get((T, d)),
             'c2D': (((b.get('darkpool_levels') or {}).get('windows') or {}).get('2D') or {}).get('centroid_top8'),
             'flip': ((b.get('gex_levels') or {}).get('latest') or {}).get('gamma_flip'),
             'net_gamma': ((b.get('greek_exposure') or {}).get('today') or {}).get('net_gamma'),
             'si_float': (si.get('latest') or {}).get('si_float'),
             'dtc': (si.get('latest') or {}).get('days_to_cover'),
             'dtc_hist': [x.get('days_to_cover') for x in ser[-3:]],
             'svr': svr[T].get(d),
             'iv30': last_at(ivrv.get('iv30'), d), 'rv21': last_at(ivrv.get('rv21_trailing'), d),
             'iv_rank': ((b.get('screener') or {}).get('iv_rank') or 0) / 100 if (b.get('screener') or {}).get('iv_rank') is not None else None}
        B.R[(T, d)] = r
        B.ROWS[T].append(r)
        added += 1
for T in B.WL:   # SVR by market date also for features days the briefs saw (features already has its own)
    for d, v in svr[T].items():
        if (T, d) in B.R and B.R[(T, d)].get('svr') is None:
            B.R[(T, d)]['svr'] = v
for d in B.DAYS:
    for k in (1, 3, 5):
        v = [x for x in (B.fwd(T, d, k) for T in B.WL) if x is not None]
        B.AVG[(d, k)] = sum(v) / len(v) if len(v) >= 15 else None

# ---------------------------------------------------------------- 2. MenthorQ fields
MQ_NG, MQ_HVL, MQ_HAS = {}, {}, set()
for T in B.WL:
    f = os.path.join(HERE, 'mq_hist', f'{T}.json')
    if not os.path.exists(f):
        continue
    j = json.load(open(f))
    for x in (j.get('metrics') or {}).get('data') or []:
        if x.get('date') and (x.get('metrics') or {}).get('net_gex') is not None:
            MQ_NG[(T, x['date'])] = x['metrics']['net_gex']
            MQ_HAS.add(T)
    lv = j.get('levels')
    for x in (lv if isinstance(lv, list) else (lv or {}).get('data') or []):
        if x.get('timestamp') and x.get('hvl') is not None:
            MQ_HVL[(T, x['timestamp'][:10])] = x['hvl']   # 20:00Z / 21:00Z = 16:00 ET, same calendar day
HVL_FIRST = min((d for (_, d) in MQ_HVL), default=None)

# ---------------------------------------------------------------- 3. rules
below, ivh, dtc_ok, near = V.below, V.ivh, V.dtc_ok, B.near
def crowd(T, d, r): return (r.get('si_float') or 0) >= 0.10 or B.svr_consec(T, d)
def mq_ng(T, d): return MQ_NG.get((T, d))
def mq_hvl(T, d): return MQ_HVL.get((T, d))

def r2_uw(T, d, r): return r['net_gamma'] < 0 and below(r) and not ivh(r)
def r2_mq(T, d, r): return mq_ng(T, d) < 0 and below(r) and not ivh(r)
def r1_uw(T, d, r): return crowd(T, d, r) and dtc_ok(r) and near(r['close'], r['flip'], 0.03) and below(r)
def r1_mq(T, d, r): return crowd(T, d, r) and dtc_ok(r) and near(r['close'], mq_hvl(T, d), 0.03) and below(r)
def r1_noflip(T, d, r): return crowd(T, d, r) and dtc_ok(r) and below(r)
def neg_uw(T, d, r): return r['net_gamma'] < 0
def neg_mq(T, d, r): return mq_ng(T, d) < 0
def below_ok(T, d, r): return below(r) and not ivh(r)

def ev(fn, lo, hi, names):
    out = []
    for T in names:
        for d in B.DAYS:
            if d < lo or d > hi:
                continue
            r = B.R.get((T, d))
            if not r or r.get('c2D') is None:
                continue
            try:
                if fn(T, d, r):
                    out.append((T, d))
            except (TypeError, ZeroDivisionError, KeyError):
                pass
    return out

def fmt(s):
    if not s:
        return '        -        '
    return f"跑输{s['hit']*100:3.0f}% 跌{s['abs']*100:3.0f}% 超额{s['exc']*100:+5.1f} n{s['n']:3d}"

def line(name, fn, lo, hi, names):
    e = ev(fn, lo, hi, names)
    return f"  {name:22s} 3D {fmt(B.stats(e, 'bear', 3))} | 5D {fmt(B.stats(e, 'bear', 5))}"

MQN = [T for T in B.WL if T in MQ_HAS]
out = []
P = out.append
P(f"panel {B.FIRST}..{B.DAYS[-1]} · brief rows added {added} (10/27+) · close mismatches >2% vs features: {len(chk)}")
P(f"MenthorQ: net GEX for {len(MQN)}/{len(B.WL)} names (no data: {', '.join(T for T in B.WL if T not in MQ_HAS)}); HVL from {HVL_FIRST}")
P("跑输 = 比 23 只等权平均差；跌 = 绝对下跌；超额 = 平均超额收益 %；同一套名单（有 MenthorQ 的 21 只）上比")
PER = [('7/22-9/24', '2026-07-22', '2026-09-24'), ('9/25-10/26', '2026-09-25', '2026-10-26'),
       ('10/27-12/02', '2026-10-27', '2026-12-31'), ('全部 7/22-12/02', '2026-07-22', '2026-12-31')]
P("\n规则 2（负 gamma + 跌破 2D + 不在 IV>RV 高位）")
for lab, lo, hi in PER:
    P(f" {lab}")
    P(line('UW net gamma<0', r2_uw, lo, hi, MQN))
    P(line('MenthorQ net GEX<0', r2_mq, lo, hi, MQN))
    P(line('对照：跌破2D且非IV高', below_ok, lo, hi, MQN))
P(f"\n规则 1（挤仓 + DTC + |收盘−flip|≤3% + 跌破 2D），HVL 只有 {HVL_FIRST} 以后")
lo = HVL_FIRST or '2026-10-21'
for lab, a, b in ((f'{lo[5:]}-12/02', lo, '2026-12-31'),):
    P(f" {lab}")
    P(line('UW vol flip', r1_uw, a, b, MQN))
    P(line('MenthorQ HVL', r1_mq, a, b, MQN))
    P(line('不看 flip（挤仓+DTC+<2D）', r1_noflip, a, b, MQN))
P(" 7/22-12/02（UW flip 全段，参考）")
P(line('UW vol flip', r1_uw, '2026-07-22', '2026-12-31', MQN))
P(line('不看 flip', r1_noflip, '2026-07-22', '2026-12-31', MQN))

# agreement between the two sources
both = [(T, d) for T in MQN for d in B.DAYS if d >= '2026-07-22' and (B.R.get((T, d)) or {}).get('net_gamma') is not None
        and mq_ng(T, d) is not None]
agree = sum(1 for T, d in both if (B.R[(T, d)]['net_gamma'] < 0) == (mq_ng(T, d) < 0))
P(f"\n两边 net gamma 正负号一致：{agree}/{len(both)} = {agree/len(both)*100:.0f}%；"
  f"UW 为负 {sum(1 for T, d in both if B.R[(T, d)]['net_gamma'] < 0)/len(both)*100:.0f}% · "
  f"MenthorQ 为负 {sum(1 for T, d in both if mq_ng(T, d) < 0)/len(both)*100:.0f}% 的票日")
fl = [(T, d) for T in MQN for d in B.DAYS if d >= (HVL_FIRST or '9') and (B.R.get((T, d)) or {}).get('flip') and mq_hvl(T, d)]
if fl:
    dif = [abs(B.R[(T, d)]['flip'] - mq_hvl(T, d)) / B.R[(T, d)]['close'] for T, d in fl if B.R[(T, d)].get('close')]
    n3u = sum(1 for T, d in fl if near(B.R[(T, d)]['close'], B.R[(T, d)]['flip'], 0.03))
    n3m = sum(1 for T, d in fl if near(B.R[(T, d)]['close'], mq_hvl(T, d), 0.03))
    P(f"UW vol flip 和 MenthorQ HVL：{len(fl)} 个票日，相差中位数 {st.median(dif)*100:.1f}% 收盘价；"
      f"收盘在 flip 3% 以内：UW {n3u/len(fl)*100:.0f}% · MenthorQ {n3m/len(fl)*100:.0f}%")

# ---------------------------------------------------------------- 4. events list for the live window
def lst(fn, lo, hi):
    return [f"{T} {d[5:]}" for T, d in ev(fn, lo, hi, MQN)]
P("\n10/27 以后的信号：")
for name, fn in (('规则2 UW', r2_uw), ('规则2 MenthorQ', r2_mq), ('规则1 UW', r1_uw), ('规则1 MenthorQ', r1_mq)):
    e = lst(fn, '2026-10-27', '2026-12-31')
    P(f"  {name}（{len(e)}）：{'、'.join(e) if e else '无'}")
txt = '\n'.join(out)
print(txt)
open(os.path.join(HERE, 'mq_rules_out.txt'), 'w').write(txt + '\n')

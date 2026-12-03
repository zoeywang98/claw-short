#!/usr/bin/env python3
"""ZZ 2026-12-03 01:43 "我记得hvl很重要": price vs MenthorQ's HVL as a signal, on the only stretch MenthorQ gives HVL history
for (the last 30 sessions, 10/21-12/02), next to the same reads on UW's vol flip. Panel and scoring from mq_rules.py."""
import contextlib, io, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
with contextlib.redirect_stdout(io.StringIO()):
    import mq_rules as M
B, V = M.B, M.V
lo, hi = M.HVL_FIRST, '2026-12-31'
N = M.MQN

def prev(T, d):
    r = B.row(T, d, -1)
    return r, (B.DAYS[B.IDX[d] - 1] if B.IDX[d] > 0 else None)
def below_hvl(T, d, r): return r['close'] < M.mq_hvl(T, d)
def above_hvl(T, d, r): return r['close'] >= M.mq_hvl(T, d)
def cross_hvl(T, d, r):
    p, pd = prev(T, d)
    return r['close'] < M.mq_hvl(T, d) and p['close'] >= M.mq_hvl(T, pd)
def below_both(T, d, r): return below_hvl(T, d, r) and V.below(r)
def below2d_above_hvl(T, d, r): return V.below(r) and above_hvl(T, d, r)
def below_flip(T, d, r): return r['close'] < r['flip']
def cross_flip(T, d, r):
    p, _ = prev(T, d)
    return r['close'] < r['flip'] and p['close'] >= p['flip']
def below_flip_2d(T, d, r): return below_flip(T, d, r) and V.below(r)
def below2d(T, d, r): return V.below(r)
def has_hvl(T, d, r): return M.mq_hvl(T, d) is not None

def fmt(s):
    if not s: return '        -'
    t = f"t{s['td']:+.1f}" if s['td'] == s['td'] else 't  -'
    return f"跑输{s['hit']*100:3.0f}% 跌{s['abs']*100:3.0f}% 超额{s['exc']*100:+5.1f} n{s['n']:3d} {t}"
def line(name, fn):
    e = M.ev(lambda T, d, r: has_hvl(T, d, r) and fn(T, d, r), lo, hi, N)
    return f"  {name:26s} 3D {fmt(B.stats(e, 'bear', 3))} | 5D {fmt(B.stats(e, 'bear', 5))}"
out = [f"{lo}..{B.DAYS[-1]}（MenthorQ 只给最近 30 天的 HVL），{len(N)} 只；跑输 = 比 23 只等权平均差；t = 按日期聚类",
       " MenthorQ HVL",
       line('收盘 < HVL', below_hvl), line('收盘 ≥ HVL', above_hvl), line('当天跌破 HVL（昨天在上面）', cross_hvl),
       line('收盘 < HVL 且 < 2D', below_both), line('收盘 < 2D 但 ≥ HVL', below2d_above_hvl),
       " UW vol flip（同样的日子）",
       line('收盘 < flip', below_flip), line('当天跌破 flip', cross_flip), line('收盘 < flip 且 < 2D', below_flip_2d),
       " 对照", line('收盘 < 2D', below2d), line('全部票日', lambda T, d, r: True)]
txt = '\n'.join(out); print(txt)
open(os.path.join(HERE, 'hvl_test_out.txt'), 'w').write(txt + '\n')

#!/usr/bin/env python3
"""HVL as MenthorQ means it - a volatility line (below it dealers are short gamma, moves get bigger): are the next 1 / 3 / 5
sessions' absolute moves bigger when the close is below MenthorQ's HVL? Each move is divided by that ticker's own average
absolute move over the window, so high-vol names don't decide it. Same days and names as hvl_test.py; UW vol flip beside it."""
import contextlib, io, os, statistics as st, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
with contextlib.redirect_stdout(io.StringIO()):
    import mq_rules as M
B = M.B
lo = M.HVL_FIRST
out = [f"{lo}..{B.DAYS[-1]}，{len(M.MQN)} 只；数字 = 之后 k 天涨跌幅绝对值 ÷ 这只票窗口内的平均绝对值（1.00 = 平常）"]
for k in (1, 3, 5):
    base = {}
    for T in M.MQN:
        v = [abs(x) for x in (B.fwd(T, d, k) for d in B.DAYS if d >= lo and M.mq_hvl(T, d) is not None) if x is not None]
        base[T] = st.mean(v) if v else None
    grp = {'MQ 收盘 < HVL': [], 'MQ 收盘 ≥ HVL': [], 'UW 收盘 < flip': [], 'UW 收盘 ≥ flip': []}
    for T in M.MQN:
        for d in B.DAYS:
            r = B.R.get((T, d))
            h = M.mq_hvl(T, d)
            f = B.fwd(T, d, k)
            if d < lo or not r or h is None or f is None or not base[T]:
                continue
            x = abs(f) / base[T]
            grp['MQ 收盘 < HVL' if r['close'] < h else 'MQ 收盘 ≥ HVL'].append(x)
            if r.get('flip'):
                grp['UW 收盘 < flip' if r['close'] < r['flip'] else 'UW 收盘 ≥ flip'].append(x)
    out.append(f" {k}D  " + ' · '.join(f"{g} {st.mean(v):.2f}（n{len(v)}）" for g, v in grp.items() if v))
txt = '\n'.join(out); print(txt)
open(os.path.join(HERE, 'hvl_vol_out.txt'), 'w').write(txt + '\n')

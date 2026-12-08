"""ZZ 2026-12-07 16:18 "但你只看ask/bid你是不知道是long 还是short的" -> 16:27 "先用 10/19 以来的数据回测".

Two proposed changes, tested on every post-close verdict since the 10-19 premarket (scan 10-16 .. 12-04):
  方案 1: rule 4's option items (put 被买 / flow 偏空 / call 写在 bid) only count when the next-day OI confirms an
          opening short (put 买开 / call 写开). A ✅ that rests on rules 1-3, or on rule 4's DP-only 派发确认
          (1M > 1W > 2D centroids, close below 2D), stays; a ✅ that rests only on rule 4's option items needs the OI.
  方案 2: every ✅ needs the next-day OI to confirm (today it is only the "⚠ 次日 OI 没确认空头" hint).
Next-day OI reading = what the 06:50 post wrote ("→ put 买开 / call 写开 / call 买开 / put 写开 / 平仓 / 看不出"),
same parser as the 11-23 study (oi_2026-11-23/base.py model_label): 偏空 = only put 买开 / call 写开.
Returns: entry at the open of the premarket day D (the OI is known before it), exit at the close of D+2 (3 days)
and D+4 (5 days); excess vs the equal-weight board of all names that day; β from 07-17 .. 10-16 daily returns vs that
board (same window as the 11-23 study). Win for a short = negative excess. No stops (ZZ 10-30).
"""
import glob, json, os, random, re, statistics as st

WS = "/Users/yuwang/.openclaw/workspace-claw-short"
HERE = os.path.dirname(os.path.abspath(__file__))
P = json.load(open(os.path.join(HERE, "prices_1y.json")))
SPY = P.pop("SPY")
days = sorted(SPY)
BEAR, BULL = {"put 买开", "call 写开"}, {"call 买开", "put 写开"}
LAB = re.compile(r"→\s*(put 买开|call 写开|call 买开|put 写开|平仓|看不出)")


def model_label(D, T):
    p = f"{WS}/daily_short/logs/{D}_premarket/{T}.reply.json"
    try:
        txt = json.load(open(p)).get("result") or ""
    except Exception:
        return None
    sec = txt.split("Options Flow", 1)[1].split("Dealer Positioning", 1)[0] if "Options Flow" in txt else ""
    L = set(LAB.findall(sec))
    if not L:
        return None
    b, u = bool(L & BEAR), bool(L & BULL)
    return "偏空" if b and not u else "偏多" if u and not b else "混合" if b and u else "平仓/看不出"


# β vs the equal-weight board, 07-17 .. 10-16 (names without enough history there: β from 10-17 .. 12-04)
def betas():
    out = {}
    for lo, hi in (("2026-07-17", "2026-10-16"), ("2026-10-17", "2026-12-04")):
        names = [T for T in P if T not in out]
        dd = [d for d in days if lo <= d <= hi]
        ok = [T for T in names if sum(d in P[T] for d in dd) >= 0.95 * len(dd)]
        if not ok:
            continue
        R = {T: {} for T in ok}
        for a, b in zip(dd, dd[1:]):
            for T in ok:
                if a in P[T] and b in P[T]:
                    R[T][b] = P[T][b][1] / P[T][a][1] - 1
        allT = [T for T in P if sum(d in P[T] for d in dd) >= 0.95 * len(dd)]
        M = {}
        for d in dd[1:]:
            xs = [P[T][d][1] / P[T][dd[dd.index(d) - 1]][1] - 1 for T in allT if d in P[T] and dd[dd.index(d) - 1] in P[T]]
            M[d] = st.mean(xs)
        for T in ok:
            common = [d for d in R[T] if d in M]
            m = [M[d] for d in common]; r = [R[T][d] for d in common]
            mm, rm = st.mean(m), st.mean(r)
            out[T] = sum((x - rm) * (y - mm) for x, y in zip(r, m)) / sum((y - mm) ** 2 for y in m)
    return out


BETA = betas()
rows = []
for d in sorted(glob.glob(f"{WS}/analysis_data/2026-*_premarket")):
    D = os.path.basename(d)[:10]
    if D < "2026-10-19" or D not in days:
        continue
    i = days.index(D)
    for f in glob.glob(d + "/*.json"):
        T = os.path.basename(f)[:-5]
        if T not in P or D not in P[T]:
            continue
        j = json.load(open(f))
        v = j.get("last_night_verdict") or ""
        w = (j.get("last_night_structure") or {}).get("darkpool_windows") or {}
        S = j.get("scan_date") or days[i - 1]
        cl = P[T].get(S, [None, None])[1]
        c = {k: (P[T][days[i + k]][1] if i + k < len(days) and days[i + k] in P[T] else None) for k in (2, 4)}
        rules = {int(x) for x in re.findall(r"\d", (re.search(r"规则\s*([\d、,，\s]+)", v) or [None, ""])[1] or "")} \
            if v.startswith("✅ 做空") else set()
        c1m, c1w, c2d = ((w.get(k) or {}).get("centroid_top8") for k in ("1M", "1W", "2D"))
        dist_confirm = bool(c1m and c1w and c2d and cl and c1m > c1w > c2d and cl < c2d)
        rows.append(dict(D=D, T=T, S=S, v=v, fresh=v.startswith("✅ 做空"), anyshort=v.startswith("✅"),
                         rules=rules, dist=dist_confirm, oi=model_label(D, T), o=P[T][D][0], c=c))

board = {}
for D in {r["D"] for r in rows}:
    for k in (2, 4):
        xs = [r["c"][k] / r["o"] - 1 for r in rows if r["D"] == D and r["c"][k]]
        board[(D, k)] = st.mean(xs) if xs else None


def xs_of(sel, k):
    out = []
    for r in sel:
        if not r["c"][k] or r["T"] not in BETA:
            continue
        x = r["c"][k] / r["o"] - 1
        out.append((r["D"], x - board[(r["D"], k)], x - BETA[r["T"]] * board[(r["D"], k)]))
    return out


def line(name, sel):
    out = [name]
    for k, lab in ((2, "3天"), (4, "5天")):
        xs = xs_of(sel, k)
        n = len(xs)
        if n < 8:
            out.append(f"{lab} n{n}"); continue
        out.append(f"{lab} n{n} 跑输{sum(e < 0 for _, e, _ in xs)/n*100:.0f}% 超额{st.mean(e for _, e, _ in xs)*100:+.1f} · "
                   f"β后跑输{sum(b < 0 for _, _, b in xs)/n*100:.0f}% β超额{st.mean(b for _, _, b in xs)*100:+.1f}")
    out.append(f"{len({r['T'] for r in sel})}只票")
    print(" | ".join(out))


def boot_diff(a, b, k, n=4000, seed=7):
    """mean β-excess of a minus b; bootstrap over days (names on one day move together); 90% interval"""
    A, B = xs_of(a, k), xs_of(b, k)
    if len(A) < 8 or len(B) < 8:
        return None
    dd = sorted({d for d, _, _ in A + B})
    byA = {d: [x for dd_, _, x in A if dd_ == d] for d in dd}
    byB = {d: [x for dd_, _, x in B if dd_ == d] for d in dd}
    rnd = random.Random(seed)
    diffs = []
    for _ in range(n):
        pick = [rnd.choice(dd) for _ in dd]
        xa = [x for d in pick for x in byA[d]]; xb = [x for d in pick for x in byB[d]]
        if xa and xb:
            diffs.append(st.mean(xa) - st.mean(xb))
    diffs.sort()
    point = st.mean(x for _, _, x in A) - st.mean(x for _, _, x in B)
    return point, diffs[int(0.05 * len(diffs))], diffs[int(0.95 * len(diffs))]


def show_diff(name, a, b):
    out = [name]
    for k, lab in ((2, "3天"), (4, "5天")):
        r = boot_diff(a, b, k)
        out.append(f"{lab} " + ("n不够" if r is None else f"{r[0]*100:+.1f}（90% 区间 {r[1]*100:+.1f} ~ {r[2]*100:+.1f}）"))
    print(" | ".join(out))


def periods(sel):
    return (("10-19–11-20（11-23 那次回测用过）", [r for r in sel if r["D"] <= "2026-11-20"]),
            ("11-21 以后（新数据）", [r for r in sel if r["D"] >= "2026-11-21"]))


F = [r for r in rows if r["fresh"]]
A_ = [r for r in rows if r["anyshort"]]
print(f"样本：盘前 {min(r['D'] for r in rows)} .. {max(r['D'] for r in rows)}，{len(rows)} 个票日；"
      f"✅ 做空 {len(F)}，含 ✅ 持有 {len(A_)}；β {len(BETA)} 只票；价格到 {days[-1]}")
print("读法：跑输% 越高、超额越负，对空头越好；3天 = D 开盘到 D+2 收盘，5天 = 到 D+4 收盘（D = 第二天早上，次日 OI 已知）")
print("\n== 基准")
line("全部 ✅ 做空", F)
line("全部 ✅（含持有）", A_)
line("⚪ 不做空", [r for r in rows if not r["anyshort"]])

print("\n== 方案 2：所有 ✅ 都要次日 OI 确认（偏空 = 只有 put 买开 / call 写开）")
conf = [r for r in F if r["oi"] == "偏空"]
nconf = [r for r in F if r["oi"] != "偏空"]
line("OI 确认 → 留下", conf)
line("OI 没确认 → 降成 ⚪", nconf)
for g in ("偏多", "混合", "平仓/看不出", None):
    line(f"   其中 {g or '没有 OI 读数'}", [r for r in F if r["oi"] == g])
show_diff("留下 − 降掉，β超额差", conf, nconf)
for nm, sel in periods(F):
    line(f"{nm} 留下", [r for r in sel if r["oi"] == "偏空"])
    line(f"{nm} 降掉", [r for r in sel if r["oi"] != "偏空"])

print("\n== 方案 1：只有规则 4 的期权项要次日 OI 确认")
solid = [r for r in F if r["rules"] & {1, 2, 3} or (4 in r["rules"] and r["dist"])]
optonly = [r for r in F if r not in solid]
line("不靠期权项（规则 1–3，或规则 4 的派发确认）→ 照留", solid)
line("只靠规则 4 期权项", optonly)
line("   其中 OI 确认 → 留下", [r for r in optonly if r["oi"] == "偏空"])
line("   其中 OI 没确认 → 降成 ⚪", [r for r in optonly if r["oi"] != "偏空"])
line("方案 1 最后留下的全部", solid + [r for r in optonly if r["oi"] == "偏空"])
show_diff("只靠期权项：留下 − 降掉，β超额差", [r for r in optonly if r["oi"] == "偏空"], [r for r in optonly if r["oi"] != "偏空"])
line("不靠期权项里 OI 确认的", [r for r in solid if r["oi"] == "偏空"])
line("不靠期权项里 OI 没确认的", [r for r in solid if r["oi"] != "偏空"])
for nm, sel in periods(F):
    s = [r for r in sel if r in solid]; o = [r for r in sel if r in optonly]
    line(f"{nm} 照留", s)
    line(f"{nm} 期权项·OI 确认", [r for r in o if r["oi"] == "偏空"])
    line(f"{nm} 期权项·OI 没确认", [r for r in o if r["oi"] != "偏空"])

print("\n== 规则拆开看（✅ 做空，一笔可以同时属于几条）")
for k in (1, 2, 3, 4):
    line(f"规则 {k}", [r for r in F if k in r["rules"]])
line("规则 4 且派发确认", [r for r in F if 4 in r["rules"] and r["dist"]])
line("规则 4 不是派发确认", [r for r in F if 4 in r["rules"] and not r["dist"]])
print("\n每天 ✅ 做空 / OI 确认 的个数：")
print(" ".join(f"{D[5:]}:{sum(1 for r in F if r['D']==D)}/{sum(1 for r in F if r['D']==D and r['oi']=='偏空')}"
               for D in sorted({r['D'] for r in F})))

print("\n== 对照 11-23 那次（它用的是全部 ✅，含 ✅ 持有）")
Ac = [r for r in A_ if r["oi"] == "偏空"]; An = [r for r in A_ if r["oi"] != "偏空"]
line("全部 ✅ · OI 确认", Ac)
line("全部 ✅ · OI 没确认", An)
show_diff("全部 ✅：确认 − 没确认，β超额差", Ac, An)
for nm, sel in periods(A_):
    line(f"{nm} 确认", [r for r in sel if r["oi"] == "偏空"])
    line(f"{nm} 没确认", [r for r in sel if r["oi"] != "偏空"])
show_diff("11-21 以后：确认 − 没确认", [r for r in A_ if r["D"] >= "2026-11-21" and r["oi"] == "偏空"],
          [r for r in A_ if r["D"] >= "2026-11-21" and r["oi"] != "偏空"])
line("只算 ✅ 持有（当天没新命中）· 确认", [r for r in A_ if not r["fresh"] and r["oi"] == "偏空"])
line("只算 ✅ 持有（当天没新命中）· 没确认", [r for r in A_ if not r["fresh"] and r["oi"] != "偏空"])
H_ = [r for r in A_ if not r["fresh"]]
show_diff("✅ 持有：确认 − 没确认", [r for r in H_ if r["oi"] == "偏空"], [r for r in H_ if r["oi"] != "偏空"])
for nm, sel in periods(H_):
    line(f"✅ 持有 {nm} 确认", [r for r in sel if r["oi"] == "偏空"])
    line(f"✅ 持有 {nm} 没确认", [r for r in sel if r["oi"] != "偏空"])
for nm, sel in periods(F):
    show_diff(f"✅ 做空 {nm}：确认 − 没确认", [r for r in sel if r["oi"] == "偏空"], [r for r in sel if r["oi"] != "偏空"])

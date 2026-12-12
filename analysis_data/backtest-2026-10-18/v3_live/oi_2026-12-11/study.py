"""Review of the "⚠ 次日 OI 没确认空头" flag (automation 8752223a, 2026-12-11; ZZ 2026-11-23 "好的": flag only, no tier
change, follow it live for 2-3 weeks). confirm.oi_flag() has appended the flag since the 11-24 06:50 run.

Same method as oi_2026-11-23 (base.py rows + study2.py β / excess / first_of_run; that study gave 5-day β-adjusted
trail 59% for OI-confirmed ✅ vs 40% for the rest, 10/19–11/20):
  rows   = every premarket confirmation (analysis_data/<D>_premarket/<T>.json), ✅ = last night's verdict starts with ✅
           (新开空, 持有中·又命中, 持有 all count, as in 11-23)
  flag   = " · ⚠ 次日 OI 没确认空头" on the 结论 line of daily_short/logs/<D>_premarket/<T>.reply.json; no flag and an
           Options Flow "→ …" OI reading = confirmed (only put 买开 / call 写开); no OI reading at all is listed apart
  return = open of D (the OI is known before it) to the close of D+2 (3天) / D+4 (5天), daily bars from the evening briefs
  excess = return minus the equal-weight average of the 23 original names that day; β-excess = return − β × that average,
           β from 07-17..10-16 daily closes vs the same average (prices.json; AMD / MU, added 11-24 / 11-25, get β from the
           same window with closes from oi_2026-12-07/prices_1y.json and are scored but not in the average)
  跑输   = excess < 0 (good for a short); 去重 = same name, same OI reading as its previous premarket row → only the first
           day counts (first_of_run on the 4-way reading S3, as in 11-23)
One deviation from 11-23: the board average is taken from the bars of all 23 names, not only the names that had a
premarket row that day (12-09 had 14 rows, 11-18 had 5); the old-period check below prints both.
"""
import io, contextlib, json, os, random, re, statistics as st, sys

HERE = os.path.dirname(os.path.abspath(__file__))
OLD = os.path.join(os.path.dirname(HERE), "oi_2026-11-23")
sys.path.insert(0, OLD)
with contextlib.redirect_stdout(io.StringIO()):
    from base import *   # noqa: F401,F403  rows, bars, days, model_label, WS, BEAR, BULL

FLAG = "⚠ 次日 OI 没确认空头"
NEW_FROM = "2026-11-24"

# ---- β: study2.py verbatim for the 23 names, then AMD / MU against the same average on the same dates
P = json.load(open(f"{WS}/analysis_data/backtest-2026-10-18/prices.json"))
WL = sorted({r["T"] for r in rows})
names = [T for T in WL if T in P]
pd = sorted(set.intersection(*[set(P[T]) for T in names]))
pd = [d for d in pd if "2026-07-17" <= d <= "2026-10-16"]
R = {T: [P[T][pd[i]][3] / P[T][pd[i - 1]][3] - 1 for i in range(1, len(pd))] for T in names}
M = [st.mean(R[T][i] for T in names) for i in range(len(pd) - 1)]
vm, mm = st.pvariance(M), st.mean(M)
BETA = {T: sum((r - st.mean(R[T])) * (m - mm) for r, m in zip(R[T], M)) / len(M) / vm for T in names}
P1 = json.load(open(os.path.join(os.path.dirname(HERE), "oi_2026-12-07", "prices_1y.json")))
for T in [T for T in WL if T not in P and T in P1]:
    if all(d in P1[T] for d in pd):
        r_ = [P1[T][pd[i]][1] / P1[T][pd[i - 1]][1] - 1 for i in range(1, len(pd))]
        BETA[T] = sum((r - st.mean(r_)) * (m - mm) for r, m in zip(r_, M)) / len(M) / vm
BOARD_NAMES = names

# ---- extra fields per row: flag, verdict kind
for r in rows:
    D, T = r["D"], r["T"]
    v = (json.load(open(f"{WS}/analysis_data/{D}_premarket/{T}.json")).get("last_night_verdict") or "")
    r["kind"] = ("新开空" if v.startswith("✅ 做空") and "持有自" not in v else "持有·又命中" if v.startswith("✅ 做空")
                 else "持有" if v.startswith("✅ 持有") else "⚪")
    p = f"{WS}/daily_short/logs/{D}_premarket/{T}.reply.json"
    txt = (json.load(open(p)).get("result") or "") if os.path.exists(p) else ""
    m = re.search(r"^\*\*结论\*\*[:：].*$", txt, re.M)
    r["concl_ok"] = bool(m and "✅" in m.group(0))
    r["flag"] = bool(m and FLAG in m.group(0))
    r["grp"] = None if not r["short"] else ("⚠" if r["flag"] else "确认" if r["S3"] == "偏空" else
                                            "无读数" if r["S3"] is None else "?")

# ---- board: equal-weight average of the 23 original names, from bars (and the 11-23 version for the check)
def board_from_bars(D, k):
    i = days.index(D)
    if i + k >= len(days):
        return None
    xs = [bars[T][days[i + k]][1] / bars[T][D][0] - 1 for T in BOARD_NAMES
          if D in bars.get(T, {}) and days[i + k] in bars[T]]
    return st.mean(xs) if len(xs) >= 15 else None

BOARD = {(D, k): board_from_bars(D, k) for D in {r["D"] for r in rows} for k in (0, 2, 4)}
BOARD_1123 = {}
for D in {r["D"] for r in rows}:
    for k in (0, 2, 4):
        xs = [r["c"][k] / r["o"] - 1 for r in rows if r["D"] == D and r["c"][k]]
        BOARD_1123[(D, k)] = st.mean(xs) if xs else None


def xs_of(sel, k, board=BOARD):
    out = []
    for r in sel:
        if not r["c"][k] or r["T"] not in BETA or board.get((r["D"], k)) is None:
            continue
        x = r["c"][k] / r["o"] - 1
        b = board[(r["D"], k)]
        out.append((r["D"], r["T"], x - b, x - BETA[r["T"]] * b))
    return out


def line(name, sel, board=BOARD):
    out = [name]
    for k, lab in ((2, "3天"), (4, "5天")):
        xs = xs_of(sel, k, board)
        n = len(xs)
        if n < 8:
            out.append(f"{lab} n{n}" + (f" 跑输{sum(e < 0 for *_, e, _ in xs)}/{n} β后跑输{sum(b < 0 for *_, b in xs)}/{n}" if n else ""))
            continue
        out.append(f"{lab} n{n} 跑输{sum(e < 0 for *_, e, _ in xs)/n*100:.0f}% 超额{st.mean(e for *_, e, _ in xs)*100:+.1f} · "
                   f"β后跑输{sum(b < 0 for *_, b in xs)/n*100:.0f}% β超额{st.mean(b for *_, b in xs)*100:+.1f}")
    out.append(f"{len({r['T'] for r in sel})}只票")
    print(" | ".join(out))


def first_of_run(sel, key="S3"):
    """same name, same reading on consecutive premarket days -> keep only the first day (study2.py)"""
    by = {}
    for r in sorted(rows, key=lambda r: (r["T"], r["D"])):
        by.setdefault(r["T"], []).append(r)
    keep = set()
    for T, rs in by.items():
        prev = None
        for r in rs:
            if r[key] != prev:
                keep.add((r["T"], r["D"]))
            prev = r[key]
    return [r for r in sel if (r["T"], r["D"]) in keep]


def boot(a, b, k, stat, n=4000, seed=7):
    """stat(a) − stat(b), resampling whole days (names on one day move together); 90% interval"""
    A, B = xs_of(a, k), xs_of(b, k)
    if len(A) < 8 or len(B) < 8:
        return None
    dd = sorted({x[0] for x in A + B})
    byA = {d: [x for x in A if x[0] == d] for d in dd}
    byB = {d: [x for x in B if x[0] == d] for d in dd}
    rnd = random.Random(seed)
    diffs = []
    for _ in range(n):
        pick = [rnd.choice(dd) for _ in dd]
        xa = [x for d in pick for x in byA[d]]
        xb = [x for d in pick for x in byB[d]]
        if xa and xb:
            diffs.append(stat(xa) - stat(xb))
    diffs.sort()
    return stat(A) - stat(B), diffs[int(0.05 * len(diffs))], diffs[int(0.95 * len(diffs))]


trail = lambda xs: sum(x[3] < 0 for x in xs) / len(xs)
bexc = lambda xs: st.mean(x[3] for x in xs)


def show_diff(name, a, b):
    out = [name]
    for k, lab in ((2, "3天"), (4, "5天")):
        r1, r2 = boot(a, b, k, trail), boot(a, b, k, bexc)
        out.append(f"{lab} " + ("n不够" if r1 is None else
                                f"β后跑输差 {r1[0]*100:+.0f} 点（90% {r1[1]*100:+.0f} ~ {r1[2]*100:+.0f}）· "
                                f"β超额差 {r2[0]*100:+.1f}（90% {r2[1]*100:+.1f} ~ {r2[2]*100:+.1f}）"))
    print(" | ".join(out))


NEW = [r for r in rows if r["short"] and r["D"] >= NEW_FROM]
OLDS = [r for r in rows if r["short"] and "2026-10-19" <= r["D"] <= "2026-11-20"]
print(f"样本：11-24 以后盘前确认 {len(sorted({r['D'] for r in NEW}))} 天（{min(r['D'] for r in NEW)} .. {max(r['D'] for r in NEW)}；"
      f"11-26 休市、12-01 没跑），✅ {len(NEW)} 个票日 / {len({r['T'] for r in NEW})} 只票；日线到 {days[-1]}")
print("读法：跑输% 越高、超额越负，对空头越好；3天 = D 开盘到 D+2 收盘，5天 = 到 D+4 收盘（D = 盘前确认那天）")
print("各天 ✅ / 带 ⚠ / 确认 / 无读数：" + " ".join(
    f"{D[5:]}:{sum(r['D'] == D for r in NEW)}/{sum(r['D'] == D and r['grp'] == '⚠' for r in NEW)}/"
    f"{sum(r['D'] == D and r['grp'] == '确认' for r in NEW)}/{sum(r['D'] == D and r['grp'] == '无读数' for r in NEW)}"
    for D in sorted({r['D'] for r in NEW})))

print("\n== 核对")
bad = [r for r in NEW if r["grp"] == "?" or (r["flag"] and r["S3"] == "偏空")]
print(f"⚠ 跟帖子 OI 读法（偏空 = 只有 put 买开 / call 写开）对不上的：{len(bad)} {[(r['D'], r['T']) for r in bad]}")
print(f"✅ 但结论行里没有 ✅ 的：{[(r['D'], r['T']) for r in NEW if not r['concl_ok']]}")
print(f"⚪ 却带 ⚠ 的（收盘 ⚪、盘前重判规则 2 升成 ✅，12-03 以前才有；按 11-23 口径不算 ✅）："
      f"{[(r['D'], r['T']) for r in rows if not r['short'] and r['flag']]}")
print(f"β 有 {len(BETA)} 只：" + " ".join(f"{T}{BETA[T]:.2f}" for T in sorted(BETA, key=lambda T: -BETA[T])))
def cut(sel, last):
    """rows as they looked when only closes through `last` were known"""
    out = []
    for r in sel:
        i = days.index(r["D"])
        out.append({**r, "c": {k: (v if i + k < len(days) and days[i + k] <= last else None) for k, v in r["c"].items()}})
    return out

print("11-23 那次的口径（板块平均 = 当天有盘前行的票），只用 11-20 以前的收盘 = 当时能算到的（应该是 n98 59% 对 n192 40%）：")
line("   OI 确认", cut([r for r in OLDS if r["S3"] == "偏空"], "2026-11-20"), BOARD_1123)
line("   其他", cut([r for r in OLDS if r["S3"] and r["S3"] != "偏空"], "2026-11-20"), BOARD_1123)
print("同样 10/19–11/20 的盘前，现在 11-17..11-20 那几天的 5 天结果也有了：")
line("   OI 确认", [r for r in OLDS if r["S3"] == "偏空"], BOARD_1123)
line("   其他", [r for r in OLDS if r["S3"] and r["S3"] != "偏空"], BOARD_1123)

print("\n== 11-24 以后（新数据），全部 ✅")
conf = [r for r in NEW if r["grp"] == "确认"]
warn = [r for r in NEW if r["grp"] == "⚠"]
line("不带 ⚠（OI 确认）", conf)
line("带 ⚠（没确认）", warn)
line("没有 OI 读数（不带 ⚠）", [r for r in NEW if r["grp"] == "无读数"])
line("全部 ✅", NEW)
line("⚪（参考）", [r for r in rows if not r["short"] and r["D"] >= NEW_FROM])
show_diff("确认 − ⚠", conf, warn)
print("   -- 同一只票连续同一读法只算第一天")
line("不带 ⚠·去重", first_of_run(conf))
line("带 ⚠·去重", first_of_run(warn))
show_diff("去重 确认 − ⚠", first_of_run(conf), first_of_run(warn))
print("   -- ⚠ 里按读法")
for g in ("偏多", "混合", "平仓/看不出"):
    line(f"⚠ {g}", [r for r in warn if r["S3"] == g])
print("   -- 按档位（新开空 = 当天新命中没持仓；持有·又命中 = 持仓中当天又命中规则；持有 = 持仓中当天没新命中）")
for kd in ("新开空", "持有·又命中", "持有"):
    line(f"{kd} 确认", [r for r in conf if r["kind"] == kd])
    line(f"{kd} ⚠", [r for r in warn if r["kind"] == kd])
fresh = lambda s: [r for r in s if r["kind"] != "持有"]
line("✅ 做空（新开空 + 又命中）确认", fresh(conf))
line("✅ 做空（新开空 + 又命中）⚠", fresh(warn))
show_diff("✅ 做空 确认 − ⚠", fresh(conf), fresh(warn))
print("   -- 分两段")
for lo, hi in (("2026-11-24", "2026-12-02"), ("2026-12-03", "2026-12-11")):
    line(f"{lo[5:]}–{hi[5:]} 确认", [r for r in conf if lo <= r["D"] <= hi])
    line(f"{lo[5:]}–{hi[5:]} ⚠", [r for r in warn if lo <= r["D"] <= hi])
print("   -- 同一只票内比较（5天 β超额：确认那几天均值 − ⚠ 那几天均值；负 = 确认的日子空得更好）")
diffs = []
for T in sorted({r["T"] for r in NEW}):
    a = [x[3] for x in xs_of([r for r in conf if r["T"] == T], 4)]
    u = [x[3] for x in xs_of([r for r in warn if r["T"] == T], 4)]
    if a and u:
        diffs.append((T, st.mean(a) - st.mean(u), len(a), len(u)))
print(" ".join(f"{T}{d*100:+.1f}({na}/{nu})" for T, d, na, nu in diffs))
if diffs:
    print(f"{sum(d < 0 for _, d, _, _ in diffs)}/{len(diffs)} 只票确认的日子更差（对空头更好）· 中位数 {st.median(d for _, d, _, _ in diffs)*100:+.1f}")

print("   -- 敏感性")
line("去掉 AMD MU：确认", [r for r in conf if r["T"] in BOARD_NAMES])
line("去掉 AMD MU：⚠", [r for r in warn if r["T"] in BOARD_NAMES])
line("11-23 的板块平均（当天有盘前行的票，含 AMD MU）：确认", conf, BOARD_1123)
line("11-23 的板块平均（当天有盘前行的票，含 AMD MU）：⚠", warn, BOARD_1123)
P1d = {T: {d: tuple(v) for d, v in P1[T].items()} for T in P1}
mis = [(T, d) for T in bars for d in bars[T] if NEW_FROM <= d <= max(P1d["SPY"]) and T in P1d and d in P1d[T]
       and (abs(bars[T][d][0] - P1d[T][d][0]) > 0.011 or abs(bars[T][d][1] - P1d[T][d][1]) > 0.011)]
print(f"日线核对：brief 的 last_22_bars 跟 UW ohlc/1d 正常盘（oi_2026-12-07/prices_1y.json，到 {max(P1d['SPY'])}）"
      f"开盘 / 收盘差超过 1 分的：{len(mis)} {mis[:8]}")

print("\n== 10/19–11/20（11-23 那次的样本，这次的板块平均）")
o_conf = [r for r in OLDS if r["S3"] == "偏空"]
o_warn = [r for r in OLDS if r["S3"] and r["S3"] != "偏空"]
line("OI 确认", o_conf)
line("其他（现在会带 ⚠）", o_warn)
line("OI 确认·去重", first_of_run(o_conf))
line("其他·去重", first_of_run(o_warn))
show_diff("确认 − 其他", o_conf, o_warn)
line("✅ 做空 确认", fresh(o_conf))
line("✅ 做空 其他", fresh(o_warn))
line("✅ 持有 确认", [r for r in o_conf if r["kind"] == "持有"])
line("✅ 持有 其他", [r for r in o_warn if r["kind"] == "持有"])

print("\n== 合起来（10/19–11/20 + 11-24 以后）")
a_conf, a_warn = o_conf + conf, o_warn + warn
line("OI 确认", a_conf)
line("没确认", a_warn)
show_diff("确认 − 没确认", a_conf, a_warn)

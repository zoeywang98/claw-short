"""期权 trap 做空监控：claw-short 跑，发到 channel 1577932033211236443。
ZZ 2026-12-03 在 #key-k：「你把这个job搬到1577932033211236443 的claw short bot里，你这里不要再跑了」。原来是 claw-general 在 #key-k 跑
（ZZ 2026-11-30：「要跑的，发到 channel 1564041909075452017」），代码、cache、state 原样搬过来；claw-general 那份停了，只留作存档。

数据：2026-12-01 起用 UW API（ZZ「不走网页了，直接用api吧」），在跑的是 run_api() / morning_api()。网页版 run() / morning()（2026-11-30 20:00
ZZ「follow claw short」）在文件后半段，只在 --web 时用；GEX/DEX 是网站的每日整链合计，重放见 r_dex_trap_site.py。

规则 = 回测 ~/olivia_extract/bt/r_dex_trap24.py（她的话：「gex变化超级大 dp又不支持 就是有trap」；COHR 8/17 → 8/18），一个字不改：
  1. 事件日（收盘后看）：当天上涨；净 DEX > 0；DEX 单日增幅在这只票过去 250 天（至少 150 天）的前 5%；净 GEX 从 < 0 变成 >= 0。
     净 GEX / DEX = 现价 0.5–1.5 倍之间所有行权价的 call + put gamma / delta 敞口之和（UW greek-exposure/strike）。
  2. trap：2 天暗池重心没有比 5 天重心高 1% 以上（现货没跟上）。      -> 发「⚠️ trap 预警」
  3. 确认：之后 3 个交易日内，收盘跌破事件日的 5 天暗池 core 下沿（每天暗池成交 15% 分位价按量加权）。 -> 发「🔻 做空信号」，次日开盘空
  4. 出场（ZZ 的赚了就走）：开盘进场后，5 天内第一次收盘赚钱就平；5 天都没赚就第 5 天收盘平。也记一个带止损的版本：收盘高过信号日最高价，次日开盘平。
  5. 期权主导（20 天期权成交额 / 股票成交额 >= 0.032）和非期权主导分开出场（ZZ 2026-11-30「那你应该在监控里区分，非期权主导和期权主导的」）：
     期权主导：赚了就走（上面第 4 条）。回测 57 笔每笔 +2.25%，91% 赚。
     非期权主导：止盈 = 事件日前 10 天最低收盘（期权推涨开始之前的位置），挂单碰到就平；止损 = 收盘回到当天 21 天暗池重心之上，次日开盘平；
       最多拿 10 天。止盈价不在进场价下方的，改用赚了就走。回测 64 笔每笔 +0.64%（赚了就走 +0.05%）；有止盈价的 42 笔 +1.23%，最差 −3.9%。
     回测脚本 ~/olivia_extract/bt/r_dex_trap_tpsl.py。
  6. 否决和提示（ZZ 2026-11-30「亏钱的笔，能不能用别的条件否决它们」；~/olivia_extract/bt/r_dex_trap_veto.py，8 个条件里两批都成立的只有 2 个）：
     ⛔ 否决：确认日有大量 call 跟进（当天新开仓 call 成交额合计 >= 前 60 天中位数 2 倍且 >= $1M）。回测被否决的 20 笔每笔 −0.29%，留下的 79 笔 +1.59%。
        信号照发，标 ⛔，单独记账（前测看否决对不对）。
        ZZ 2026-12-02「我觉得可以继续观察，你可以说赚了就走」：期权主导的 ⛔ 改说「继续观察，要做就赚了就走」（回测这 9 笔赚了就走每笔 +0.41%，8 笔赚，
        最差 −8.8%）；非期权主导的 ⛔ 还是「不建议做」（11 笔：止盈止损 −0.86%，赚了就走 −2.14%）。~/olivia_extract/bt/r_dex_trap_veto_exits.py。
  日K只用正常盘那一行（UW ohlc/1d 每天有盘前 pr / 正常盘 r / 盘后 po 三行；2026-12-02 那次存成了盘后的，TSM 出了假的第 1 天平仓）。
     ℹ️ 提示：大盘强（SPY 在 50 天均线上且 20 天上涨）。这种时候回测每笔 +0.86%，大盘不强时 +2.20%；只提示，不否决。
     ⚠️ 不要给 trap 加高-IVR / squeeze 否决（ZZ 2026-12-01）：trap 里 IVR 和核心做空是反的。~/olivia_extract/bt/r_trap_sharpen.py（判定先写好）：
        确认做空按 IVR 分，IVR>=80 = 最好的一档，每笔 +1.78%、91% 赚（35 笔）；IVR<80 +0.53%。原因：trap 是期权把价拉上去、暗池不跟 →
        破位，IVR 高 = 这波是期权吹的泡，破位时 IV 泡一塌跌得更狠；核心做空里高 IVR = 空头挤进极端 = 被逼空，正相反。所以 trap 的信号不按 IVR
        过滤、更不否决高 IVR。真负G（netGEX<0）组 +1.04 略好于弹簧 +0.77，但两组都正、也不拿来当门槛。图 claude.ai/artifact/1FuEq3s2x8xGha7nCPxQKC。
        信号/预警行标 IVR（ZZ 2026-12-01「api 不是有了吗」）：IVR 这一项用 ivr() 从 API 取（站点每日 GEX 没有 IV），其余数据全走网页；高 IVR 只标「最好的一档、不否决」，不当门槛。
  财报：未来 5 个交易日（这里按 7 个日历日）有财报的事件不报。
回测结果（74 笔从没看过的新事件，2024-08 → 2026-05）：赚了就走每笔 +0.79%，82% 赚，比随机做空多 +1.11 [+0.24, +1.90]。

用法：
  python3 dex_trap_monitor.py            每天收盘后跑：更新数据、找事件和确认、跟踪已开的空单，打印要发的话；没东西打印 NO_REPLY
  python3 dex_trap_monitor.py --seed     从回测数据建 cache（只跑一次）
  python3 dex_trap_monitor.py --replay   用 cache 重放，检查和回测的确认日对得上
  python3 dex_trap_monitor.py --dry      跑一遍但不改 state（看会发什么）
  python3 dex_trap_monitor.py --morning  开盘前（每个交易日一条，ZZ 2026-12-10「trap以后盘前也说」）：查昨天确认的信号当天有没有大量 call 跟进
                                         （UW 次日 ~06:45 发布），发 ⛔ 否决 / ✅ 照做；再列没平的空单今天怎么出场、在等确认的预警；都没有也发一行。
                                         加 --dry 只打印不改 state；DEX_TRAP_DATE=YYYY-MM-DD 按某天算（不看钟点）
只发 ticker / 日期到 UW；token 从 ~/.openclaw/.env 读，不打印。
"""
import os, sys, json, time, datetime as dt, urllib.request, concurrent.futures as cf
import numpy as np
from zoneinfo import ZoneInfo
HERE=os.path.dirname(os.path.abspath(__file__)); CACHE=os.path.join(HERE,'cache'); STATE=os.environ.get('DEX_TRAP_STATE') or os.path.join(HERE,'state'); NY=ZoneInfo('America/New_York')
SCACHE=os.path.join(HERE,'cache_site')   # the UW website's daily GEX/DEX per name (gex_<T>.json)
BT=os.path.expanduser('~/olivia_extract/bt')
f=lambda x: float(x) if x not in (None,'') else 0.0
def daily_bars(rows):
    """UW ohlc/1d gives up to 3 rows per date, market_time pr / r / po (newest date first).  Keep the regular session only:
    {date: [open, high, low, close, regular volume]}.  Rows without market_time are taken as they are.
    Bug fixed 2026-12-02: update() used to keep whichever row came last for a date; that run stored the after-hours ('po') bar
    for the last 10 dates (TSM 11/27 open 353.66 / close 352.83 instead of 352.64 / 353.34 -> a false day-1 exit)."""
    out={}
    for r in rows or []:
        if r.get('market_time') not in (None,'r'): continue
        d=str(r.get('date') or r.get('start_time'))[:10]
        out[d]=[f(r['open']),f(r['high']),f(r['low']),f(r['close']),f(r.get('total_volume') or r.get('volume'))]
    return out
# ---------------------------------------------------------------- UW
_tok=[None]; CALLS=[0]; LIMIT=[False]
# ZZ 2026-11-30 "follow claw short" -> website data (API_DISABLED=True). ZZ 2026-12-01 "不走网页了，直接用api吧" -> back to the API:
# API_DISABLED=False, the live path = run_api()/morning_api() (per-strike near-spot GEX/DEX = the original r_dex_trap24.py 口径).
# The website version (run()/morning() + the SITE section) is kept below as a reference/fallback, not called. Token from ~/.openclaw/.env, never printed.
API_DISABLED=False
def tok():
    if _tok[0] is None:
        for line in open(os.path.expanduser('~/.openclaw/.env')):
            if line.startswith('UW_API_TOKEN='): _tok[0]=line.split('=',1)[1].strip().strip('"').strip("'")
    return _tok[0]
def get(path):
    if API_DISABLED or LIMIT[0]: return None
    CALLS[0]+=1
    req=urllib.request.Request('https://api.unusualwhales.com'+path,headers={'Authorization':'Bearer '+tok(),'Accept':'application/json','User-Agent':'Mozilla/5.0'})
    for k in range(4):
        try:
            with urllib.request.urlopen(req,timeout=60) as r: return json.load(r)
        except urllib.error.HTTPError as e:
            body=e.read()[:300].decode(errors='ignore')
            if 'daily_request_limit_hit' in body: LIMIT[0]=True; return None
            if e.code in (404,422): return None
            time.sleep(2+2*k)
        except Exception: time.sleep(2+2*k)
    return None
# ---------------------------------------------------------------- per-name math (same as r_dex_trap24.run)
def centroid(levels):
    a=[(p,w) for p,w,*_ in (levels or []) if w and w>0]
    if not a: return None
    return sum(p*w for p,w in a)/sum(w for _,w in a)
def edge15(levels):
    a=sorted((p,w) for p,w,*_ in (levels or []) if w and w>0)
    if not a: return None,0.0
    tot=sum(w for _,w in a); c=0.0
    for p,w in a:
        c+=w
        if c/tot>=0.15: return p,tot
    return a[-1][0],tot
def net_from_rows(rows,raw):
    r=[x for x in rows if x[0] and 0.5*raw<=x[0]<=1.5*raw]
    if len(r)<5: return None
    return [sum((x[1] or 0)+(x[2] or 0) for x in r), sum((x[3] or 0)+(x[4] or 0) for x in r)]
def raw_close(c,levels):
    t1=centroid(levels)
    if t1 is None: return c
    return c if 0.7<t1/c<1.4 else t1
def roll_centroid(days,dp,i,n):
    pw=w=0.0
    for d in days[max(0,i-n+1):i+1]:
        for p,v,*_ in dp.get(d) or []:
            if v and v>0: pw+=p*v; w+=v
    return pw/w if w>0 else None
def c21_at(c,days,k):
    """21-session dark-pool centroid ending at days[k] (split-era days carry their mass at the close)"""
    pw=w=0.0; m_=0
    for d in days[max(0,k-20):k+1]:
        a=[(p,v) for p,v,*_ in (c['dp'].get(d) or []) if v and v>0]
        if not a: continue
        s_=sum(v for _,v in a); m=sum(p*v for p,v in a)/s_; cl=c['px'][d][3]
        if not 0.7<m/cl<1.4: m=cl
        pw+=m*s_; w+=s_; m_+=1
    return pw/w if (w>0 and m_>=15) else None
def call_follow(t,D):
    """opening-call premium (OI up by at least half the volume) traded ON day D vs the median of the prior 60 sessions.  Same as the backtest:
    UW oi-change rows are keyed by their last_date (the session the trades happened), so day D's trades come with the file published the NEXT morning (~06:45 ET).
    Returns (veto True/False, premium) or (None, None) when day D is not published yet."""
    p=os.path.join(CACHE,f'oi_{t}.json'); O=json.load(open(p)) if os.path.exists(p) else {}
    c=load(t); days=[d for d in sorted(c['px']) if d<=D][-61:]
    allp=sorted(c['px']); after=[d for d in allp if d>D]
    today=today_et().isoformat(); nxt=after[0] if after else today      # the file that carries day D's trades
    fetch=[d for d in allp if days[0]<d<=D]+[nxt]
    for q in fetch:
        if q in O.get('_fetched',[]): continue
        j=get(f'/api/stock/{t}/oi-change?date={q}&limit=50')
        if j is None or 'data' not in j: continue
        for r in j['data']:
            ld=str(r.get('last_date') or '')[:10]; sym=r.get('option_symbol') or ''
            if not ld or len(sym)<9: continue
            O.setdefault(ld,0.0)
            if sym[-9]=='C':
                dif=f(r.get('oi_diff_plain')); vol=f(r.get('volume'))
                if dif>0 and dif>=0.5*vol: O[ld]+=f(r.get('prev_total_premium'))
        if j['data']: O.setdefault('_fetched',[]).append(q)
    json.dump(O,open(p,'w'))
    if D not in O: return None,None
    hist=[O[d] for d in days[:-1] if d in O]
    if len(hist)<20: return None,O[D]
    med=float(np.median(hist)); return bool(med>0 and O[D]>=2*med and O[D]>=1e6),O[D]
def spy_strong(D):
    o=get('/api/stock/SPY/ohlc/1d?timeframe=6M&limit=600'); px={d:b[3] for d,b in daily_bars((o or {}).get('data')).items()}
    ds=[d for d in sorted(px) if d<=D]
    if len(ds)<51: return None
    C_=np.array([px[d] for d in ds]); return bool(C_[-1]>C_[-50:].mean() and C_[-1]>C_[-21])
def ratio20(days,px,ov,i):
    x=[]
    for d in days[max(0,i-19):i+1]:
        if d in ov and px[d][4]>0 and px[d][3]>0: x.append((ov[d][2]+ov[d][3])/(px[d][3]*px[d][4]))
    return float(np.mean(x)) if len(x)>=10 else None
def scan(c):
    """c = cache dict of one name.  Returns (events, confirmations) as lists of dicts over the whole cached history."""
    px=c['px']; days=sorted(px); n=len(days); C=np.array([px[d][3] for d in days],float); dp=c['dp']; gd=c['gd']
    gex=np.array([gd[d][0] if d in gd else np.nan for d in days]); dex=np.array([gd[d][1] if d in gd else np.nan for d in days]); dd=np.diff(dex,prepend=np.nan)
    er=sorted(c.get('er',[])); ev=[]; cf_=[]
    for i in range(1,n):
        d=days[i]; past=dd[max(0,i-250):i]; past=past[~np.isnan(past)]
        if np.isnan(dd[i]) or np.isnan(gex[i]) or np.isnan(gex[i-1]) or len(past)<150: continue
        if not (C[i]>C[i-1] and dex[i]>0 and dd[i]>=np.percentile(past,95) and gex[i-1]<0<=gex[i]): continue
        s2=roll_centroid(days,dp,i,2); m5=roll_centroid(days,dp,i,5)
        if s2 is None or m5 is None or s2>=m5*1.01: continue
        d0=dt.date.fromisoformat(d)
        if any(0<(dt.date.fromisoformat(x)-d0).days<=7 for x in er): continue
        e=[edge15(dp.get(days[k])) for k in range(max(0,i-4),i+1)]; e=[(p,v) for p,v in e if p is not None and v>0]
        if not e: continue
        lo=sum(p*v for p,v in e)/sum(v for _,v in e); t1=centroid(dp.get(d))
        if t1 and not 0.7<t1/C[i]<1.4: lo=lo*C[i]/t1
        prev=dd[i-1] if not np.isnan(dd[i-1]) else None
        rec=dict(t=c['t'],d=d,close=float(C[i]),core_lo=round(float(lo),4),dex=float(dex[i]),dex_prev=float(dex[i-1]) if not np.isnan(dex[i-1]) else None,gex=float(gex[i]),gex_prev=float(gex[i-1]),ratio=ratio20(days,px,c.get('ov',{}),i))
        ev.append(rec)
        tp=float(C[max(0,i-10):i].min())
        for k in range(i+1,min(i+4,n)):
            if C[k]<lo: cf_.append(dict(rec,conf_d=days[k],conf_close=float(C[k]),stop=float(px[days[k]][1]),tp=tp)); break
    return ev,cf_
# ---------------------------------------------------------------- cache
def cpath(t): return os.path.join(CACHE,f'{t}.json')
def load(t):
    p=cpath(t); return json.load(open(p)) if os.path.exists(p) else None
def save(c):
    days=sorted(c['px'])[-420:]; c['px']={d:c['px'][d] for d in days}; keep=set(days[-40:])
    c['dp']={d:v for d,v in c['dp'].items() if d in keep}; c['gd']={d:v for d,v in c['gd'].items() if d>=days[0]}; c['ov']={d:v for d,v in c.get('ov',{}).items() if d in set(days[-60:])}
    json.dump(c,open(cpath(c['t']),'w'))
def seed():
    """build cache/ from the backtest files (names = the 281 tested + the 19 option-dominated names)"""
    sys.path.insert(0,BT); os.chdir(BT)
    import r_dp_migrate as DM
    names=[]
    for smp,t,px0,lv,G,*_ in DM.names():
        if t=='WOLF': continue
        names.append((t,smp,lv,G))
    U=json.load(open('uw_optdom_universe.json'))['order'][:60]
    for t in U: names.append((t,'optdom',json.load(open(f'uw_optdom_dp/{t}.json')),json.load(open(f'uw_optdom_gex/{t}.json'))))
    ER={}; ER.update(DM.RM.ER); [ER.update(json.load(open(p))) for p in ('uw_oos_er.json','uw_oos2_er.json','uw_oos3_er.json','uw_optdom_er.json')]
    out=[]
    for t,grp,lv,G in names:
        pxp=f'uw_full_px/{t}.json' if os.path.exists(f'uw_full_px/{t}.json') else f'uw_optdom_px/{t}.json'
        px=json.load(open(pxp)); px=px.get('px',px)
        G2=json.load(open(f'uw_gex24/{t}.json')) if os.path.exists(f'uw_gex24/{t}.json') else {}; GG={**G2,**G}
        D2=json.load(open(f'uw_dp24/{t}.json')) if os.path.exists(f'uw_dp24/{t}.json') else {}; DP={**D2,**lv}
        gd={}
        for d,rows in GG.items():
            if d not in px: continue
            v=net_from_rows(rows,raw_close(px[d][3],DP.get(d)))
            if v: gd[d]=v
        ov=json.load(open(f'uw_optvol/{t}.json')) if os.path.exists(f'uw_optvol/{t}.json') else {}
        c=dict(t=t,grp=grp,px=px,gd=gd,dp=DP,ov=ov,er=sorted(ER.get(t,[])))
        json.dump(c,open(cpath(t)+'.full','w')); save(dict(c)); out.append((t,grp))
    json.dump(out,open(os.path.join(HERE,'names.json'),'w')); print('seeded',len(out),'names')
# ---------------------------------------------------------------- daily update
def today_et(): return dt.datetime.now(NY).date()
def update(t,c,D):
    """fetch day D for one name: bar, gamma rows, dark pool levels, option volume"""
    o=get(f'/api/stock/{t}/ohlc/1d?timeframe=1M&limit=90')     # 3 rows a day -> ~22 regular-session days
    c['px'].update(daily_bars((o or {}).get('data')))
    if D not in c['px']: return False
    j=get(f'/api/darkpool/{t}/price-levels?date={D}')
    if j and 'data' in j: c['dp'][D]=[[f(r['price']),f(r['dark_pool_volume']),f(r['regular_volume'])] for r in j['data']]
    g=get(f'/api/stock/{t}/greek-exposure/strike?date={D}')
    if g and g.get('data'):
        rows=[[f(r['strike']),f(r.get('call_gex')),f(r.get('put_gex')),f(r.get('call_delta')),f(r.get('put_delta'))] for r in g['data']]
        v=net_from_rows(rows,raw_close(c['px'][D][3],c['dp'].get(D)))
        if v: c['gd'][D]=v
    ov=get(f'/api/stock/{t}/options-volume?limit=30')
    for r in (ov or {}).get('data') or []: c.setdefault('ov',{})[r['date']]=[f(r.get('call_volume')),f(r.get('put_volume')),f(r.get('call_premium')),f(r.get('put_premium'))]
    return D in c['gd'] and D in c['dp']
def refresh_earnings(t,c):
    e=get(f'/api/earnings/{t}')
    if e and e.get('data'): c['er']=sorted({str(r.get('report_date'))[:10] for r in e['data'] if r.get('report_date')})
def fmt_ratio(r): return '' if r is None else (f"，期权主导 {r:.3f}" if r>=0.032 else f"，期权占比 {r:.3f}")
def veto_line(p,v,prem):
    """one line of the morning check.  ZZ 2026-12-02 (#key-k, under the ⛔TSM 平仓)「我觉得可以继续观察，你可以说赚了就走」:
    option-dominated + ⛔ -> keep watching, 赚了就走 (its exit anyway).  Backtest ~/olivia_extract/bt/r_dex_trap_veto_exits.py: those 9 vetoed trades
    +0.41% each under 赚了就走, 8 won, worst UPST -8.8%.  Non-option-dominated + ⛔ stays 不建议做: 11 trades, 止盈止损 -0.86%, 赚了就走 -2.14%."""
    if not v: return f"- {p['t']}：✅ 没有大量 call 跟进（新开仓 call ${(prem or 0)/1e6:.1f}M），开盘照空"
    head=f"- {p['t']}：⛔ {p['conf_d'][5:].replace('-','/')} 有大量 call 跟进（新开仓 call ${prem/1e6:.1f}M，平时的 2 倍以上）"
    if p.get('mode')=='zz' or (p.get('ratio') or 0)>=0.032:
        return head+"，期权主导：继续观察，要做就赚了就走（5 天内第一次收盘赚钱就平；回测这类 9 笔每笔 +0.4%，8 笔赚，最差 −8.8%）"
    return head+"，非期权主导：只记账不建议做（回测这类 11 笔，止盈止损每笔 −0.9%，赚了就走 −2.1%）"
def veto_hint(ratio):
    """the tail of a 🔻 signal line: what the morning check will do"""
    return (' ｜明早开盘前查今天有没有大量 call 跟进，有就标 ⛔（继续观察，要做就赚了就走）' if (ratio or 0)>=0.032
            else ' ｜明早开盘前查今天有没有大量 call 跟进，有就否决')
def run_api(dry=False):
    """the API version (until 2026-11-30 17:20; API token dead + ZZ \"follow claw short\"); kept for reference, not called"""
    D=os.environ.get('DEX_TRAP_DATE') or today_et().isoformat(); st_p=os.path.join(STATE,'state.json'); S=json.load(open(st_p)) if os.path.exists(st_p) else dict(done=[],watch=[],open=[],closed=[])
    if dt.date.fromisoformat(D).weekday()>=5 or D in S['done']: print('NO_REPLY'); return
    names=json.load(open(os.path.join(HERE,'names.json'))); C={t:load(t) for t,_ in names}
    weekly=(dt.date.fromisoformat(D).weekday()==0)
    def one(t):
        c=C[t]
        if c is None: return t,False
        if weekly: refresh_earnings(t,c)
        return t,update(t,c,D)
    with cf.ThreadPoolExecutor(8) as ex: res=dict(ex.map(one,[t for t,_ in names]))
    have=sum(res.values())
    if LIMIT[0] or have<0.6*len(names):
        log(dict(d=D,ts=time.time(),note='data not ready',have=have,n=len(names),calls=CALLS[0],limit=LIMIT[0]))
        print('NO_REPLY'); return            # UW has not published today's data yet; the next scheduled run tries again
    msgs=[]; new_watch=[]; new_sig=[]
    for t,_ in names:
        c=C[t]
        if not c or not res.get(t): continue
        if not dry: save(c)
        ev,cfs=scan(c)
        for e in ev:
            if e['d']==D: new_watch.append(e)
        for e in cfs:
            if e['conf_d']==D: new_sig.append(e)
    # open positions: entry at the next open, exit by ZZ's rule
    still=[]; exits=[]
    for p in S['open']:
        c=C.get(p['t']); px=c['px'] if c else {}; alld=sorted(px); days=[d for d in alld if d>p['conf_d']]
        if not days: still.append(p); continue
        e=px[days[0]][0]; p['entry']=e; p['entry_d']=days[0]
        mode=p.get('mode') or ('zz' if (p.get('ratio') or 0)>=0.032 else 'tpsl'); p['mode']=mode
        z=None
        for k,d in enumerate(days[:5]):
            if px[d][3]<e: z=dict(d=d,px=px[d][3],pnl=(1-px[d][3]/e)*100,day=k+1,how='赚了就走'); break
        if z is None and len(days)>=5: d=days[4]; z=dict(d=d,px=px[d][3],pnl=(1-px[d][3]/e)*100,day=5,how='5 天没赚')
        t2=None; tp=p.get('tp'); tp=tp if (tp is not None and tp<e) else None
        for k,d in enumerate(days[:10]):
            if k>0:
                pd=days[k-1]; c21=c21_at(c,alld,alld.index(pd))
                if c21 is not None and px[pd][3]>c21: t2=dict(d=d,px=px[d][0],pnl=(1-px[d][0]/e)*100,day=k+1,how=f'止损（{pd[5:]} 收盘 {px[pd][3]:.2f} 回到 21 天暗池重心 {c21:.2f} 之上）'); break
            if tp is not None and px[d][2]<=tp: fx=min(tp,px[d][0]); t2=dict(d=d,px=fx,pnl=(1-fx/e)*100,day=k+1,how=f'止盈（碰到起涨点 {tp:.2f}）'); break
            if tp is None and k<5 and px[d][3]<e: t2=dict(d=d,px=px[d][3],pnl=(1-px[d][3]/e)*100,day=k+1,how='没有止盈价，赚了就走'); break
        if t2 is None and len(days)>=10: d=days[9]; t2=dict(d=d,px=px[d][3],pnl=(1-px[d][3]/e)*100,day=10,how='满 10 天')
        main=z if mode=='zz' else t2
        if main: p['exit']=main; p['exit_zz']=z; p['exit_tpsl']=t2; exits.append(p)
        else: still.append(p)
    strong=spy_strong(D) if new_sig else None
    for e in new_sig:
        e['veto']=None   # day D's option trades are published tomorrow ~06:45 ET; the --morning run decides
        still.append(dict(t=e['t'],d=e['d'],conf_d=e['conf_d'],core_lo=e['core_lo'],stop=e['stop'],ratio=e['ratio'],tp=e.get('tp'),mode='zz' if (e['ratio'] or 0)>=0.032 else 'tpsl',veto=None,spy_strong=strong))
    # IVR tag (confirm-day IVR for signals, event-day IVR for watches); logged with the signal
    for e in new_sig: e['ivr']=ivr(e['t'],e['conf_d'])
    for e in new_watch: e['ivr']=ivr(e['t'],e['d'])
    # messages (short: one line per name)
    md=lambda d: d[5:].replace('-','/')
    if new_sig:
        msgs.append(f"🔻 **期权 trap 做空信号** {md(D)} 收盘（明天开盘空；期权主导的赚了就走，非期权主导的按起涨点止盈、21 天暗池重心止损）")
        if strong: msgs.append("ℹ️ 大盘强（SPY 在 50 天线上且 20 天上涨）：回测这种时候每笔 +0.86%，大盘不强时 +2.20%")
        for e in sorted(new_sig,key=lambda e:-(e['ratio'] or 0)):
            if (e['ratio'] or 0)>=0.032: plan='出场：赚了就走（5 天内第一次收盘赚钱）'
            else:
                c=C[e['t']]; alld=sorted(c['px']); c21=c21_at(c,alld,alld.index(e['conf_d'])); tp=e.get('tp')
                plan=('止盈 '+(f"{tp:.2f}（起涨点）" if tp is not None and tp<e['conf_close'] else '无（起涨点不在下方，改用赚了就走）'))+(f"，止损：收盘回到 21 天暗池重心之上（现在 {c21:.2f}）" if c21 else '')+'，最多 10 天'
            vt=veto_hint(e['ratio'])
            msgs.append(f"- {e['t']} 收 {e['conf_close']:.2f} 跌破暗池 core {e['core_lo']:.2f}（{md(e['d'])} 期权突然看多、暗池没跟上{fmt_ratio(e['ratio'])}{iv_sig(e.get('ivr'))}）| {plan}{vt}")
    if new_watch:
        msgs.append(f"⚠️ **trap 预警** {md(D)}（GEX 翻正 + DEX 暴增，暗池没跟上；3 天内收盘跌破下面的价位才空）")
        for e in sorted(new_watch,key=lambda e:-(e['ratio'] or 0)):
            mult=f"DEX ×{e['dex']/e['dex_prev']:.1f}" if e['dex_prev'] and e['dex_prev']>0 else "DEX 由负转正"
            msgs.append(f"- {e['t']} 收 {e['close']:.2f}，{mult}，跌破 {e['core_lo']:.2f} 才算确认{fmt_ratio(e['ratio'])}{iv_sig(e.get('ivr'),note=False)}")
    if exits:
        msgs.append(f"📒 **平仓**")
        for p in exits:
            x=p['exit']; other=p.get('exit_tpsl') if p['mode']=='zz' else p.get('exit_zz')
            on=('另一种出场（起涨点止盈 + 21 天重心止损）' if p['mode']=='zz' else '另一种出场（赚了就走）')+(f" {other['pnl']:+.1f}%" if other else ' 还没结束')
            msgs.append(f"- {'⛔' if p.get('veto') else ''}{p['t']}（{'期权主导' if p['mode']=='zz' else '非期权主导'}）{md(p['entry_d'])} 开 {p['entry']:.2f} 空 → {md(x['d'])} {x['px']:.2f}，{x['pnl']:+.1f}%（第 {x['day']} 天，{x['how']}）｜{on}")
    if not dry:
        S['done']=(S['done']+[D])[-30:]; S['open']=still; S['closed']+=exits; S['watch']=(S.get('watch',[])+new_watch)[-200:]
        json.dump(S,open(st_p,'w'),ensure_ascii=False,indent=1)
        log(dict(d=D,ts=time.time(),watch=new_watch,signals=new_sig,exits=exits,calls=CALLS[0],have=have))
    print('\n'.join(msgs) if msgs else 'NO_REPLY')
# ---------------------------------------------------------------- morning post (ZZ 2026-12-10 #claw-short-trap「trap以后盘前也说」)
# One post every trading morning, also when there is nothing to veto-check (until 12-09 those mornings printed NO_REPLY):
#   🔻 signals from the last close: the call-follow veto as before (⛔ / ✅) + the pre-market price vs the event's dark-pool core;
#   shorts still on: day n, the last close vs the entry, and what ends it today under run_api()'s exits.  A close above the 21-session
#     dark-pool centroid means out at the NEXT open, which the evening run only books after that open: the morning post says it first;
#   ⚠️ warnings still inside their 3-session window: today's confirmation level;
#   none of these: one line.
# Pre-market prices are reference only; every rule still runs on closes.  Timing: from the 06:45 run (UW publishes the previous session's
# OI ~06:45 ET); a veto check whose OI is still missing at 09:10 is posted as not checked.  No SPY pre-market bars = market holiday -> NO_REPLY.
MORNING_FROM=6*60+40; MORNING_LATE=9*60+10; MORNING_END=9*60+25
def mmdd(d): return d[5:].replace('-','/')
def premarket_last(t,D):
    """last pre-market (market_time pr) 5-minute close of day D from UW ohlc/5m; None if there is none (yet)"""
    j=get(f'/api/stock/{t}/ohlc/5m?date={D}')
    pr=sorted((str(r.get('start_time')),f(r.get('close'))) for r in ((j or {}).get('data') or [])
              if r.get('market_time')=='pr' and str(r.get('start_time'))[:10]==D and r.get('close') not in (None,''))
    return pr[-1][1] if pr else None
def last_sessions(D):
    """completed regular sessions before D (SPY daily bars, regular rows only); [] if UW did not answer"""
    o=get('/api/stock/SPY/ohlc/1d?timeframe=1M&limit=90')
    return [d for d in sorted(daily_bars((o or {}).get('data'))) if d<D]
def new_line(p,c,v,prem,pm=None):
    """a 🔻 from the last close (short at today's open): the veto line + where the stock is pre-market vs the event's dark-pool core"""
    cl=((c or {}).get('px',{}).get(p['conf_d']) or [None]*4)[3]
    tail=(f"{mmdd(p['conf_d'])} 收 {cl:.2f}" if cl else '')+(f"，盘前 {pm:.2f}（在暗池 core {p['core_lo']:.2f} {'下方' if pm<p['core_lo'] else '上方'}）" if pm else '')
    head=(veto_line(p,v,prem) if v is not None else
          f"- {p['t']}：⏳ {mmdd(p['conf_d'])} 的 OI 到现在还没公布，call 跟进没查成（明早补查）；信号是今天开盘空")
    return head+(f"｜{tail.lstrip('，')}" if tail else '')
def held_line(p,c,D,pm=None):
    """a short already on (entered at the open after conf_d): day n, the last close vs the entry, and what ends it today. Same exits as
    run_api(): option-dominated (zz) = the first close below the entry within 5 sessions, else the 5th close; the rest (tpsl) = a close
    above that session's 21-session dark-pool centroid -> out at the next open (from day 2 on), the take-profit level if it is below the
    entry (touch = out), else 赚了就走 within 5 sessions; at most 10 sessions."""
    px=c['px']; alld=sorted(d for d in px if d<D); P=alld[-1]; days=[d for d in alld if d>p['conf_d']]
    e=px[days[0]][0]; cl=px[P][3]; pnl=(1-cl/e)*100; m=len(days)+1; zz=p.get('mode')=='zz'
    s=(f"- {'⛔' if p.get('veto') else ''}{p['t']} 空单第 {m} 天（{mmdd(days[0])} 开 {e:.2f} 空，{'期权主导' if zz else '非期权主导'}）："
       f"{mmdd(P)} 收 {cl:.2f}，{'浮盈' if pnl>=0 else '浮亏'} {abs(pnl):.1f}%"+(f"，盘前 {pm:.2f}" if pm else ''))
    if zz:
        return s+'｜'+('今天第 5 天，收盘平（不论赚亏）' if m>=5 else f"今天收盘低于 {e:.2f} 就平（赚了就走）；没赚的话第 5 天收盘平")
    c21=c21_at(c,alld,len(alld)-1)
    if c21 is not None and cl>c21: return s+f"｜{mmdd(P)} 收盘高过 21 天暗池重心 {c21:.2f} → 今天开盘平（止损）"
    tp=p.get('tp'); tp=tp if (tp is not None and tp<e) else None; parts=[]
    if tp is not None: parts.append(f"止盈 {tp:.2f} 挂单，碰到就平")
    elif m<=5: parts.append(f"今天收盘低于 {e:.2f} 就平（没有止盈价，赚了就走，只看前 5 天）")
    if c21 is not None: parts.append(f"收盘高过 21 天暗池重心（{mmdd(P)} 是 {c21:.2f}）就次日开盘平")
    parts.append('今天第 10 天，收盘平' if m>=10 else '最多 10 天')
    return s+'｜'+'；'.join(parts)
def watch_line(e,c,D,pm=None):
    """a ⚠️ warning still waiting (confirmation = a close below the event's dark-pool core within 3 sessions after the event); None otherwise"""
    px=c['px']; alld=sorted(d for d in px if d<D)
    if not alld or e['d'] not in px or e['d']>alld[-1]: return None
    after=[d for d in alld if d>e['d']]; lo=e['core_lo']; P=alld[-1]
    if len(after)>=3 or any(px[d][3]<lo for d in after): return None
    return (f"- {e['t']}（{mmdd(e['d'])} ⚠️ 预警）今天收盘跌破 {lo:.2f} 就确认、次日开盘空（3 天里的第 {len(after)+1} 天）｜{mmdd(P)} 收 {px[P][3]:.2f}"
            +(f"，盘前 {pm:.2f}" if pm else ''))
def morning_api(dry=False):
    """before the open, once per trading day (see the block above): veto check of the last 🔻, shorts on, warnings waiting"""
    st_p=os.path.join(STATE,'state.json'); S=json.load(open(st_p)) if os.path.exists(st_p) else None
    D=os.environ.get('DEX_TRAP_DATE') or today_et().isoformat(); live=not os.environ.get('DEX_TRAP_DATE')
    now=dt.datetime.now(NY); mins=now.hour*60+now.minute
    if not S or dt.date.fromisoformat(D).weekday()>=5: print('NO_REPLY'); return
    if live and (mins<MORNING_FROM or mins>MORNING_END or S.get('morning_posted')==D): print('NO_REPLY'); return
    if premarket_last('SPY',D) is None:            # no pre-market session today: market holiday (or UW's 5-minute bars are down)
        if live and mins>=MORNING_LATE: log(dict(d=D,ts=time.time(),morning='no SPY pre-market bars (holiday?)',calls=CALLS[0]))
        print('NO_REPLY'); return
    late=(not live) or mins>=MORNING_LATE
    todo=[p for p in S['open'] if p.get('veto') is None and not p.get('veto_checked') and p['conf_d']<D]
    res={}
    for p in todo:
        v,prem=call_follow(p['t'],p['conf_d'])
        if v is None and prem is None:              # the confirm day's OI is not out yet
            if not late: print('NO_REPLY'); return  # the next run (15 min later) tries again
            continue
        res[id(p)]=(bool(v),prem)
    C={t:load(t) for t in {p['t'] for p in S['open']}|{e['t'] for e in S.get('watch',[])}}
    new=[]; held=[]; wat=[]; seen=set()
    for p in S['open']:
        c=C.get(p['t']); alld=[d for d in sorted(c['px']) if d<D] if c else []
        if not alld or p['conf_d']>alld[-1]: continue
        (new if p['conf_d']==alld[-1] else held).append(p)
    for e in reversed(S.get('watch',[])):
        if (e['t'],e['d']) in seen or not C.get(e['t']): continue
        seen.add((e['t'],e['d']))
        if watch_line(e,C[e['t']],D): wat.append(e)
    wat.sort(key=lambda e:(e['d'],e['t']))
    pm={t:premarket_last(t,D) for t in {p['t'] for p in new+held}|{e['t'] for e in wat}}
    cal=last_sessions(D); last=max([d for d in S['done'] if d<D],default=None)
    stale=bool(cal) and last is not None and last<cal[-1]
    L=[]
    if stale: L.append(f"⚠️ {mmdd(cal[-1])} 收盘后的 trap 扫描没跑完（UW 数据没齐），下面是 {mmdd(last)} 收盘的状态，没算上 {mmdd(cal[-1])}")
    for p in new:
        v,prem=res.get(id(p)) or ((p.get('veto'),p.get('call_prem')) if p.get('veto_checked') else (None,None))
        L.append(new_line(p,C[p['t']],v,prem,pm.get(p['t'])))
    for p in held:
        if id(p) in res: L.append(veto_line(p,*res[id(p)])+f"（{mmdd(p['conf_d'])} 的信号，OI 今天才查到）")
        L.append(held_line(p,C[p['t']],D,pm.get(p['t'])))
    for e in wat: L.append(watch_line(e,C[e['t']],D,pm.get(e['t'])))
    hdr=f"☀️ **trap 开盘前** {mmdd(D)}"
    msg=(hdr+(f"（按 {mmdd(last)} 收盘）" if last else '')+'\n'+'\n'.join(L) if L else
         hdr+'：'+(f"按 {mmdd(last)} 收盘，" if last else '')+'没有要开的空单、没平的空单，也没有在等确认的预警')
    if not dry:
        for p in todo:
            if id(p) in res: p['veto'],p['call_prem']=res[id(p)]; p['veto_checked']=D
        S['morning_posted']=D
        json.dump(S,open(st_p,'w'),ensure_ascii=False,indent=1)
        log(dict(d=D,ts=time.time(),morning=[(p['t'],res[id(p)][0] if id(p) in res else None) for p in todo],
                 new=[p['t'] for p in new],held=[p['t'] for p in held],watch=[e['t'] for e in wat],stale=stale,calls=CALLS[0]))
    print(msg)
# ================================================================ UW website version (ZZ 2026-11-30 "follow claw short")
# Same rule, data from the logged-in UW site (workspace-claw-general/uw_web/uwsite.py = claw-short's uwweb.py: DICloak, else Zoey's Chrome).
#   GEX/DEX: the site has no per-strike EOD greek exposure (the API /greek-exposure/strike band sum of the backtest), so the daily
#     WHOLE-CHAIN series /api/gex/<T> is used (= API /greek-exposure). Replay ~/olivia_extract/bt/r_dex_trap_site.py (verdict fixed
#     before running): 113 confirmed shorts 2024-06 →, +0.88%/trade, 83% win, +0.99 vs random [+0.37, +1.57] (API: 132, +1.08, +1.24).
#     Its 'close' = the official close (74,736 / 74,750 name-days equal the API close).
#   Dark pool: /api/flow/dark/price_levels/<T>?day_range=k = the latest k+1 sessions summed (= API price-levels, claw-short 11-22);
#     single days by subtraction. Daily OHLC: /api/companies/<T>/get_historical_prices (= API OHLC). Options $: /api/market_state_all/<T>.
#   Stock volume for the option-dominated ratio: regular-session 5m candles summed (API's regular volume is 0–10% higher: auctions);
#     earnings: /api/calendar/catalysts; veto OI: /api/oi_changes/chains?order=oi_diff_plain&sort_direction=desc&limit=50&date=
#     (= the API oi-change sums exactly, TSM 8 days).
UWSITE_DIR='/Users/yuwang/.openclaw/workspace-claw-general/uw_web'   # --web fallback only: claw-general's copy of uwsf/uwweb.py (claw-short's own has SITE_DISABLED since 12-02)
class SiteDown(RuntimeError): pass
_web=[None]; SCALLS=[0]
def _uwsite():
    if UWSITE_DIR not in sys.path: sys.path.insert(0,UWSITE_DIR)
    import uwsite
    return uwsite
def web():
    if _web[0] is None: _web[0]=_uwsite().UWWeb(open_tab=True)
    return _web[0]
def sget(paths,chunk=20,timeout=180):
    """{key: site path} -> {key: parsed JSON or None}; requests go out from the UW tab 20 at a time (6 in flight)"""
    U=_uwsite(); out={}; items=[(str(k),k,v) for k,v in paths.items()]   # labels travel as JSON strings
    for i in range(0,len(items),chunk):
        part={sk:v for sk,_,v in items[i:i+chunk]}; back={sk:k for sk,k,_ in items[i:i+chunk]}
        try: res=web().finish(web().start(part),timeout=timeout)
        except U.WebUnavailable as e: raise SiteDown(str(e)) from None
        for sk,r in res.items(): out[back[sk]]=None if r['error'] else r['body']; SCALLS[0]+=1
    return out
def site_close():
    if _web[0] is not None:
        try: _web[0].close()
        except Exception: pass
def sg_path(t): return os.path.join(SCACHE,f'gex_{t}.json')
def sg_load(t):
    p=sg_path(t)
    return {r['date']:r for r in json.load(open(p))} if os.path.exists(p) else {}
def sg_save(t,rows):
    json.dump([rows[d] for d in sorted(rows)][-800:],open(sg_path(t),'w'))
def sg_series(rows):
    days=sorted(rows); C=np.array([f(rows[d]['close']) for d in days]); G=np.array([f(rows[d]['call_gex'])+f(rows[d]['put_gex']) for d in days])
    X=np.array([f(rows[d]['call_delta'])+f(rows[d]['put_delta']) for d in days]); return days,C,G,X
def sg_event(C,G,X,i,up=True):
    """r_dex_trap24 conditions on the site series: up day, net DEX > 0, one-day DEX rise >= 95th pct of the prior 250 (>= 150), GEX < 0 -> >= 0.
    up=False leaves the up-day test to the caller (the live run checks it on the daily prices, in case the row's close lags)"""
    if i<1: return False
    dd=np.diff(X,prepend=np.nan); past=dd[max(0,i-250):i]; past=past[~np.isnan(past)]
    if np.isnan(dd[i]) or np.isnan(G[i]) or np.isnan(G[i-1]) or len(past)<150: return False
    return bool((C[i]>C[i-1] or not up) and X[i]>0 and dd[i]>=np.percentile(past,95) and G[i-1]<0<=G[i])
def _lv(body):
    rows=body if isinstance(body,list) else ((body or {}).get('data') or [])
    return {f(r['price']):[f(r.get('dark_pool_volume')),f(r.get('regular_volume'))] for r in rows if r.get('price') not in (None,'')}
def dp_windows(t,ks):
    """{k: {price: [dark, lit]}} for day_range k (the latest k+1 sessions summed)"""
    W=sget({k:f'/api/flow/dark/price_levels/{t}?day_range={k}' for k in ks})
    if any(W[k] is None for k in ks): return None
    return {k:_lv(W[k]) for k in ks}
def dp_days(win,n):
    """per-day levels [[price, dark, lit], ...] of the latest n sessions, oldest first, from the cumulative windows 0..n-1"""
    out=[]
    for k in range(n):
        cur=win[k]; prev=win[k-1] if k>0 else {}
        out.append([[p,max(0.0,v[0]-prev.get(p,[0,0])[0]),max(0.0,v[1]-prev.get(p,[0,0])[1])] for p,v in cur.items()])
    return out[::-1]
def hist(ts,limit=15):
    """{T: {date: [o,h,l,c,v]}} from the site's daily prices (= API OHLC; volume is the full-day count)"""
    W=sget({t:f'/api/companies/{t}/get_historical_prices?limit={limit}' for t in ts}); out={}
    for t,b in W.items():
        out[t]={r['date']:[f(r['open_price']),f(r['high_price']),f(r['low_price']),f(r['close_price']),f(r['volume'])] for r in ((b or {}).get('history') or []) if r.get('close_price')}
    return out
def ratio20_site(t,D):
    """20-session option premium / stock dollar volume (regular-session volume from 5m candles), None if < 10 days"""
    W=sget({'m':f'/api/market_state_all/{t}?limit=25','c':f'/api/ticker_candles_by_range/{t}/5m/v3?interval=1m'})
    m=W['m'] if isinstance(W['m'],list) else ((W['m'] or {}).get('data') or [])
    rows=((W['c'] or {}).get('data') or []); vol={}
    for x in rows:
        if x.get('market')!='r': continue
        d=(dt.datetime.fromisoformat(str(x['start']).replace('Z','+00:00')).astimezone(NY)).date().isoformat(); vol[d]=vol.get(d,0.0)+f(x.get('vol'))
    xs=[]
    for r in sorted(m,key=lambda r:r['date']):
        d=r['date']
        if d>D or d not in vol or not vol[d] or not f(r.get('close')): continue
        xs.append((f(r.get('call_premium'))+f(r.get('put_premium')))/(f(r['close'])*vol[d]))
    xs=xs[-20:]
    return float(np.mean(xs)) if len(xs)>=10 else None
def earnings_soon(ts,D):
    """tickers with an earnings report within 7 calendar days after D (None if the site didn't answer)"""
    d0=dt.date.fromisoformat(D)
    W=sget({'e':f"/api/calendar/catalysts?tickers={','.join(ts)}&date_min={(d0+dt.timedelta(days=1)).isoformat()}&date_max={(d0+dt.timedelta(days=7)).isoformat()}&types=earnings&per_page=200"})
    if W['e'] is None: return None
    return {r.get('ticker') for r in (W['e'].get('data') or []) if r.get('type')=='earnings'}
def c21_site(t,close):
    """21-session dark-pool centroid ending at the site's latest session (split-era guard as c21_at)"""
    w=dp_windows(t,[20])
    if not w: return None
    a=[(p,v[0]) for p,v in w[20].items() if v[0]>0]
    if not a: return None
    m=sum(p*v for p,v in a)/sum(v for _,v in a)
    return m if 0.7<m/close<1.4 else close
def spy_strong_site(D):
    px=hist(['SPY'],limit=80).get('SPY') or {}; ds=[d for d in sorted(px) if d<=D]
    if len(ds)<51: return None
    C_=np.array([px[d][3] for d in ds]); return bool(C_[-1]>C_[-50:].mean() and C_[-1]>C_[-21])
# IVR for the signal/watch lines (ZZ 2026-12-01 "api 不是有了吗"): the ONLY field taken from the API; every signal-driving datum still
# comes from the website. Method = bt/r_trap_sharpen.py: percentile of implied_volatility over the trailing 250 sessions. Verified
# 2026-12-01 against the backtest (TSM 11-16=84, GLW 7-13=99, PANW 4-10=89). Cached per name in cache_iv/; None if the API is unreachable.
IVCACHE=os.path.join(HERE,'cache_iv')
def _api_iv(t):
    req=urllib.request.Request(f'https://api.unusualwhales.com/api/stock/{t}/volatility/realized?limit=400',
        headers={'Authorization':'Bearer '+(tok() or ''),'Accept':'application/json','User-Agent':'Mozilla/5.0'})
    for _ in range(3):
        try:
            with urllib.request.urlopen(req,timeout=60) as r: return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (404,422): return None
        except Exception: pass
        time.sleep(1.5)
    return None
def ivr(t,D):
    """IVR at date D = percentile of implied_volatility over the trailing 250 sessions. Returns an int, or None if unavailable."""
    os.makedirs(IVCACHE,exist_ok=True); p=os.path.join(IVCACHE,f'{t}.json')
    s=json.load(open(p)) if os.path.exists(p) else {}
    if D not in s and (not tok() is None):
        j=_api_iv(t)
        if j and j.get('data'):
            s={str(r['date'])[:10]:float(r['implied_volatility']) for r in j['data'] if r.get('implied_volatility')}
            json.dump(s,open(p,'w'))
    dts=sorted(x for x in s if x<=D)
    if D not in s or len(dts)<60: return None
    h=[s[x] for x in dts][-250:]
    return round(float(np.sum(np.array(h)<=s[D])/len(h)*100))
def iv_sig(v,note=True):
    if v is None: return ''
    return f"，IVR {v}"+("（高 IVR = trap 回测里最好的一档 +1.78%/91%，不否决）" if (note and v>=80) else "")
def run(dry=False):
    D=os.environ.get('DEX_TRAP_DATE') or today_et().isoformat(); st_p=os.path.join(STATE,'state.json'); S=json.load(open(st_p)) if os.path.exists(st_p) else dict(done=[],watch=[],open=[],closed=[])
    if dt.date.fromisoformat(D).weekday()>=5 or D in S['done']: print('NO_REPLY'); return
    names=[t for t,_ in json.load(open(os.path.join(HERE,'names.json')))]
    try:
        # 1. the site's daily GEX/DEX (last month) for every name, merged into cache_site/
        W=sget({t:f'/api/gex/{t}?timespan=1m' for t in names}); R={}; have=0
        for t in names:
            rows=sg_load(t)
            for r in ((W.get(t) or {}).get('data') or []): rows[r['date']]=r
            R[t]=rows; have+=D in rows
            if not dry and W.get(t): sg_save(t,rows)
        if have<0.6*len(names):
            log(dict(d=D,ts=time.time(),note='site data not ready',have=have,n=len(names),site_calls=SCALLS[0])); print('NO_REPLY'); return
        # 2. today's events on the site series
        pre=[]
        for t in names:
            rows=R[t]
            if D not in rows: continue
            days,C,G,X=sg_series(rows); i=days.index(D)
            if sg_event(C,G,X,i,up=False): pre.append((t,days,C,G,X,i))
        # daily prices (= API OHLC) for the event names, the names on watch and the open shorts: closes for the up-day test and the confirmations
        need=sorted({c[0] for c in pre}|{e['t'] for e in S.get('watch',[])}|{p['t'] for p in S['open']})
        px=hist(need) if need else {}
        cand=[]
        for t,days,C,G,X,i in pre:
            P=px.get(t) or {}; ds=[d for d in sorted(P) if d<=D]
            if len(ds)>=2 and ds[-1]==D: C=C.copy(); C[i]=P[D][3]; C[i-1]=P[ds[-2]][3]
            if C[i]>C[i-1]: cand.append((t,days,C,G,X,i))
        new_watch=[]; notes=[]
        if cand:
            er=earnings_soon([t for t,*_ in cand],D)
            if er is None: notes.append('财报日期没查到，没按财报过滤')
            for t,days,C,G,X,i in cand:
                if er and t in er: continue
                win=dp_windows(t,range(5))
                if not win: notes.append(f'{t} 暗池价位没拉到'); continue
                lv=dp_days(win,5); s2=centroid([[p,v[0]] for p,v in win[1].items()]); m5=centroid([[p,v[0]] for p,v in win[4].items()])
                if s2 is None or m5 is None or s2>=m5*1.01: continue          # dark pool followed: no trap
                e=[edge15(x) for x in lv]; e=[(p,v) for p,v in e if p is not None and v>0]
                if not e: continue
                lo=sum(p*v for p,v in e)/sum(v for _,v in e); t1=centroid(lv[-1])
                if t1 and not 0.7<t1/C[i]<1.4: lo=lo*C[i]/t1
                new_watch.append(dict(t=t,d=D,close=float(C[i]),core_lo=round(float(lo),4),dex=float(X[i]),dex_prev=float(X[i-1]),gex=float(G[i]),gex_prev=float(G[i-1]),
                                      ratio=ratio20_site(t,D),tp=float(C[max(0,i-10):i].min()),src='site'))
        # 3. confirmations: a close below the event's dark-pool core within 3 sessions
        still_w=[]; new_sig=[]
        for e in S.get('watch',[]):
            P=px.get(e['t']) or {}; after=[d for d in sorted(P) if e['d']<d<=D]
            if not after or D not in P: still_w.append(e); continue
            if len(after)>3 or any(P[d][3]<e['core_lo'] for d in after[:-1]): continue   # expired / already handled
            if P[D][3]<e['core_lo']: new_sig.append(dict(e,conf_d=D,conf_close=P[D][3],stop=P[D][1]))
            elif len(after)<3: still_w.append(e)
        # 4. open shorts: entry at the next open, exits as before (tpsl needs the 21-session dark-pool centroid: stored daily)
        still=[]; exits=[]
        for p in S['open']:
            P=px.get(p['t']) or {}; days=[d for d in sorted(P) if d>p['conf_d']]
            if p.get('mode')=='tpsl' and D in P and not dry: p.setdefault('c21',{})[D]=c21_site(p['t'],P[D][3])
            if not days: still.append(p); continue
            e_=P[days[0]][0]; p['entry']=e_; p['entry_d']=days[0]
            mode=p.get('mode') or ('zz' if (p.get('ratio') or 0)>=0.032 else 'tpsl'); p['mode']=mode
            z=None
            for k,d in enumerate(days[:5]):
                if P[d][3]<e_: z=dict(d=d,px=P[d][3],pnl=(1-P[d][3]/e_)*100,day=k+1,how='赚了就走'); break
            if z is None and len(days)>=5: d=days[4]; z=dict(d=d,px=P[d][3],pnl=(1-P[d][3]/e_)*100,day=5,how='5 天没赚')
            t2=None; tp=p.get('tp'); tp=tp if (tp is not None and tp<e_) else None
            for k,d in enumerate(days[:10]):
                if k>0:
                    pd=days[k-1]; c21=(p.get('c21') or {}).get(pd)
                    if c21 is not None and P[pd][3]>c21: t2=dict(d=d,px=P[d][0],pnl=(1-P[d][0]/e_)*100,day=k+1,how=f'止损（{pd[5:]} 收盘 {P[pd][3]:.2f} 回到 21 天暗池重心 {c21:.2f} 之上）'); break
                if tp is not None and P[d][2]<=tp: fx=min(tp,P[d][0]); t2=dict(d=d,px=fx,pnl=(1-fx/e_)*100,day=k+1,how=f'止盈（碰到起涨点 {tp:.2f}）'); break
                if tp is None and k<5 and P[d][3]<e_: t2=dict(d=d,px=P[d][3],pnl=(1-P[d][3]/e_)*100,day=k+1,how='没有止盈价，赚了就走'); break
            if t2 is None and len(days)>=10: d=days[9]; t2=dict(d=d,px=P[d][3],pnl=(1-P[d][3]/e_)*100,day=10,how='满 10 天')
            main=z if mode=='zz' else t2
            if main: p['exit']=main; p['exit_zz']=z; p['exit_tpsl']=t2; exits.append(p)
            else: still.append(p)
        strong=spy_strong_site(D) if new_sig else None
        c21_now={}
        for e in new_sig:
            mode='zz' if (e.get('ratio') or 0)>=0.032 else 'tpsl'
            q=dict(t=e['t'],d=e['d'],conf_d=e['conf_d'],core_lo=e['core_lo'],stop=e['stop'],ratio=e.get('ratio'),tp=e.get('tp'),mode=mode,veto=None,spy_strong=strong,src=e.get('src','site'))
            if mode=='tpsl':
                c21_now[e['t']]=c21_site(e['t'],e['conf_close']); q['c21']={D:c21_now[e['t']]}
            still.append(q)
    except SiteDown as ex:
        log(dict(d=D,ts=time.time(),note='site down',err=str(ex)[:300],site_calls=SCALLS[0])); site_close()
        h=dt.datetime.now(NY).hour
        print(f"⚠️ 期权 trap 监控：UW 网页拿不到（{str(ex)[:160]}），这次没跑，下一个整点再试" if h>=21 else 'NO_REPLY'); return
    finally:
        site_close()
    # IVR tag (API-only; ZZ 2026-12-01 "api 不是有了吗"): confirm-day IVR for signals, event-day IVR for watches; gets logged too
    for e in new_sig: e['ivr']=ivr(e['t'],e['conf_d'])
    for e in new_watch: e['ivr']=ivr(e['t'],e['d'])
    # messages (one line per name)
    md=lambda d: d[5:].replace('-','/'); msgs=[]
    if new_sig:
        msgs.append(f"🔻 **期权 trap 做空信号** {md(D)} 收盘（明天开盘空；期权主导的赚了就走，非期权主导的按起涨点止盈、21 天暗池重心止损）")
        if strong: msgs.append("ℹ️ 大盘强（SPY 在 50 天线上且 20 天上涨）：回测这种时候每笔 +0.86%，大盘不强时 +2.20%")
        for e in sorted(new_sig,key=lambda e:-(e.get('ratio') or 0)):
            if (e.get('ratio') or 0)>=0.032: plan='出场：赚了就走（5 天内第一次收盘赚钱）'
            else:
                tp=e.get('tp'); c21=c21_now.get(e['t'])
                plan=('止盈 '+(f"{tp:.2f}（起涨点）" if tp is not None and tp<e['conf_close'] else '无（起涨点不在下方，改用赚了就走）'))+(f"，止损：收盘回到 21 天暗池重心之上（现在 {c21:.2f}）" if c21 else '')+'，最多 10 天'
            msgs.append(f"- {e['t']} 收 {e['conf_close']:.2f} 跌破暗池 core {e['core_lo']:.2f}（{md(e['d'])} 期权突然看多、暗池没跟上{fmt_ratio(e.get('ratio'))}{iv_sig(e.get('ivr'))}）| {plan}{veto_hint(e.get('ratio'))}")
    if new_watch:
        msgs.append(f"⚠️ **trap 预警** {md(D)}（GEX 翻正 + DEX 暴增，暗池没跟上；3 天内收盘跌破下面的价位才空）")
        for e in sorted(new_watch,key=lambda e:-(e.get('ratio') or 0)):
            mult=f"DEX ×{e['dex']/e['dex_prev']:.1f}" if e['dex_prev'] and e['dex_prev']>0 else "DEX 由负转正"
            msgs.append(f"- {e['t']} 收 {e['close']:.2f}，{mult}，跌破 {e['core_lo']:.2f} 才算确认{fmt_ratio(e.get('ratio'))}{iv_sig(e.get('ivr'),note=False)}")
    if exits:
        msgs.append("📒 **平仓**")
        for p in exits:
            x=p['exit']; other=p.get('exit_tpsl') if p['mode']=='zz' else p.get('exit_zz')
            on=('另一种出场（起涨点止盈 + 21 天重心止损）' if p['mode']=='zz' else '另一种出场（赚了就走）')+(f" {other['pnl']:+.1f}%" if other else ' 还没结束')
            msgs.append(f"- {'⛔' if p.get('veto') else ''}{p['t']}（{'期权主导' if p['mode']=='zz' else '非期权主导'}）{md(p['entry_d'])} 开 {p['entry']:.2f} 空 → {md(x['d'])} {x['px']:.2f}，{x['pnl']:+.1f}%（第 {x['day']} 天，{x['how']}）｜{on}")
    if msgs and notes: msgs.append('（'+'；'.join(notes)+'）')
    if not dry:
        S['done']=(S['done']+[D])[-30:]; S['open']=still; S['closed']+=exits; S['watch']=(still_w+new_watch)[-200:]
        json.dump(S,open(st_p,'w'),ensure_ascii=False,indent=1)
        log(dict(d=D,ts=time.time(),watch=new_watch,signals=new_sig,exits=exits,notes=notes,site_calls=SCALLS[0],have=have,cand=[c[0] for c in cand]))
    print('\n'.join(msgs) if msgs else 'NO_REPLY')
def call_follow_site(t,D):
    """call_follow() on the site's OI-change files (same rows as the API's: order oi_diff_plain desc, 50 per file)"""
    p=os.path.join(CACHE,f'oi_{t}.json'); O=json.load(open(p)) if os.path.exists(p) else {}
    alld=sorted(sg_load(t)); days=[d for d in alld if d<=D][-61:]
    if len(days)<21: return None,None
    after=[d for d in alld if d>D]; today=today_et().isoformat(); nxt=after[0] if after else today
    fetch=[d for d in alld if days[0]<d<=D]+[nxt]; todo=[q for q in fetch if q not in O.get('_fetched',[])]
    W=sget({q:f'/api/oi_changes/chains?ticker_symbol={t}&order=oi_diff_plain&sort_direction=desc&limit=50&date={q}' for q in todo}) if todo else {}
    for q in todo:
        rows=(W.get(q) or {}).get('data') or []
        for r in rows:
            ld=str(r.get('last_date') or '')[:10]; sym=r.get('option_symbol') or ''
            if not ld or len(sym)<9: continue
            O.setdefault(ld,0.0)
            if sym[-9]=='C':
                dif=f(r.get('oi_diff_plain')); vol=f(r.get('volume'))
                if dif>0 and dif>=0.5*vol: O[ld]+=f(r.get('prev_total_premium'))
        if rows: O.setdefault('_fetched',[]).append(q)
    json.dump(O,open(p,'w'))
    if D not in O: return None,None
    histv=[O[d] for d in days[:-1] if d in O]
    if len(histv)<20: return None,O[D]
    med=float(np.median(histv)); return bool(med>0 and O[D]>=2*med and O[D]>=1e6),O[D]
def morning():
    """before the open: the call-follow veto for signals confirmed on the previous session (site OI files)"""
    st_p=os.path.join(STATE,'state.json'); S=json.load(open(st_p)) if os.path.exists(st_p) else None
    D=os.environ.get('DEX_TRAP_DATE') or today_et().isoformat(); now=dt.datetime.now(NY)
    if not S or dt.date.fromisoformat(D).weekday()>=5 or (not os.environ.get('DEX_TRAP_DATE') and now.hour*60+now.minute>9*60+25): print('NO_REPLY'); return
    todo=[p for p in S['open'] if p.get('veto') is None and not p.get('veto_checked') and p['conf_d']<D]
    if not todo: print('NO_REPLY'); return
    msgs=[]; done=0
    try:
        for p in todo:
            v,prem=call_follow_site(p['t'],p['conf_d'])
            if v is None and prem is None: continue          # not published yet; the next run tries again
            p['veto']=bool(v); p['veto_checked']=D; p['call_prem']=prem; done+=1
            msgs.append(veto_line(p,v,prem))
    except SiteDown as ex:
        log(dict(d=D,ts=time.time(),morning='site down',err=str(ex)[:300])); site_close()
        print(f"⚠️ 期权 trap 开盘前否决检查：UW 网页拿不到（{str(ex)[:160]}）" if now.hour*60+now.minute>=9*60+10 else 'NO_REPLY'); return
    finally:
        site_close()
    if not done: print('NO_REPLY'); return
    json.dump(S,open(st_p,'w'),ensure_ascii=False,indent=1); log(dict(d=D,ts=time.time(),morning=[(p['t'],p.get('veto')) for p in todo],site_calls=SCALLS[0]))
    print(f"☀️ **开盘前否决检查** {D[5:].replace('-','/')}\n"+'\n'.join(msgs))
def log(rec):
    with open(os.path.join(STATE,'log.jsonl'),'a') as fh: fh.write(json.dumps(rec,ensure_ascii=False)+'\n')
def replay():
    """recompute confirmations from the full seed files and compare with the backtest's confirmed trap events"""
    names=json.load(open(os.path.join(HERE,'names.json'))); mine=set()
    for t,_ in names:
        p=cpath(t)+'.full'
        if not os.path.exists(p): continue
        c=json.load(open(p)); _,cfs=scan(c)
        for e in cfs:
            if e['d']>='2024-06-01': mine.add((t,e['d'],e['conf_d']))
    bt=json.load(open(os.path.join(BT,'res_dex_trap24_trades.json'))); theirs={(e['t'],e['d'],e['conf']['d']) for e in bt if e['trap'] and 'conf' in e}
    both=mine&theirs; print(f"回放确认 {len(mine)} 个，回测确认 {len(theirs)} 个，对上 {len(both)} 个；只在回放 {len(mine-theirs)}，只在回测 {len(theirs-mine)}")
    print(' 只在回放（前 10）:',sorted(mine-theirs)[:10]); print(' 只在回测（前 10）:',sorted(theirs-mine)[:10])
if __name__=='__main__':
    a=sys.argv[1:]
    if '--seed' in a: seed()
    elif '--replay' in a: replay()
    elif '--web' in a: morning() if '--morning' in a else run(dry='--dry' in a)   # old website path, kept as fallback
    elif '--morning' in a: morning_api(dry='--dry' in a)
    else: run_api(dry='--dry' in a)

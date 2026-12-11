# 期权 trap 做空监控（claw-short，channel 1577932033211236443）

ZZ 2026-12-03 在 #key-k：「你把这个job搬到1577932033211236443 的claw short bot里，你这里不要再跑了」。原来是 claw-general 在 #key-k 跑（ZZ 2026-11-30：「要跑的，发到 channel 1564041909075452017」）。12-03 01:40 代码、cache、state 原样复制到这里；claw-general 的两个任务停了，它那份（`workspace-claw-general/key_k/dex_trap/`）只留作存档，脚本会拒绝运行。这里的规则和改动记录就是本文件；12-03 之前的改动也记在 `workspace-claw-general/key_k/RULEBOOK.md` 〇。

- 脚本：`dex_trap_monitor.py`（规则写在文件开头）；测试 `python3 -m unittest discover -s tests`（在本目录跑）
- 回测：`~/olivia_extract/bt/r_dex_trap24.py`（结果 `res_dex_trap24.txt`，逐笔 `res_dex_trap24_trades.json`）；最早版本 `r_dex_trap.py`
- 定时任务：OpenClaw 93ea390e「期权 trap 做空监控（收盘后）」，agent claw-short，cron `20 17-21 * * 1-5` 美东，announce → discord `channel:1577932033211236443`（账号 default = claw-short bot）
  - 每小时试一次：UW 当天 gamma / 暗池数据有六成以上的票齐了才算，跑成功后当天其余几次输出 NO_REPLY
- 开盘前否决检查：OpenClaw 6d7eb10c「期权 trap 开盘前否决检查」，cron `*/15 6-9 * * 1-5` 美东（09:25 以后不跑），`--morning`，同一个频道
  - **每个交易日早上都发一条（ZZ 2026-12-10 在本频道：「trap以后盘前也说」）**。以前只有前一晚出了 🔻 才发（12-09、12-10 WMT 拿着也没发）。现在 06:45 那次发（UW ~06:45 公布前一天的 OI），一天一条（state 里记 `morning_posted`），内容：
    - 前一晚的 🔻：⛔ / ✅ 和以前一样，后面加收盘价、盘前价在暗池 core 上方还是下方
    - 没平的空单：第几天、进场价、昨收浮盈亏、盘前价，今天什么情况平（按 `run_api()` 的出场：期权主导 = 收盘低于进场价就平、第 5 天收盘平；非期权主导 = 止盈价挂单 / 没止盈价就前 5 天赚了就走，收盘高过 21 天暗池重心次日开盘平，最多 10 天）。前一天收盘已经高过 21 天重心的，直接写「今天开盘平（止损）」——收盘后那次要等开盘以后才记这笔平仓，早上先说
    - 还在 3 天确认期里的 ⚠️ 预警：今天收盘跌破多少就确认、是第几天
    - 都没有：一行「没有要开的空单、没平的空单，也没有在等确认的预警」
    - 盘前价只作参考（UW `ohlc/5m` 最后一根 pr），规则照旧按收盘判。前一晚扫描没跑完会在第一行写出来
    - 🔻 的 OI 到 09:10 还没出：照发，那只写「⏳ 没查成，明早补查」。SPY 没有盘前成交 = 休市，不发
    - 试跑：`DEX_TRAP_DATE=YYYY-MM-DD python3 dex_trap_monitor.py --morning --dry`（不看钟点、不改 state）
- 旧任务（claw-general，发 #key-k，12-03 停了）：1b75b1d5、53fbed39
- git：claw-short 每天自动提交并推到 GitHub；`cache/`、`cache_site/`、`cache_iv/`（约 190 MB）写进了 `.gitignore`，只提交代码、README、names.json、state、tests
- 网页后备（`--web`）还是用 `workspace-claw-general/uw_web/uwsite.py`（claw-short 自己的 `uwsf/uwweb.py` 12-02 起 SITE_DISABLED）
- 名单：`names.json`，299 只 = 回测用过的 281 只（她的 47 + 三批样本外，去掉 WOLF）+ 19 只期权主导新票
- 数据：`cache/{T}.json`（日K、每天净 GEX/DEX、近 40 天暗池分价、近 60 天期权成交）；`cache/{T}.json.full` = 种子完整历史，只给 `--replay` 用
- 状态：`state/state.json`（已跑日期、预警、未平的空单、已平的）；`state/log.jsonl` 每天一行

## 数据来源：直接用 API（ZZ 2026-12-01「不走网页了，直接用api吧」）
- 2026-12-01 起切回 API：`API_DISABLED=False`，live 路径 = `run_api()` / `morning_api()`（dispatch 默认→`run_api`，`--morning`→`morning_api`；`--web` 才走旧网页版）。两个 OpenClaw job 的 argv 没变（纯跑脚本 / 带 `--morning`），靠 dispatch 切，不用改 job。
- GEX/DEX 口径回到**按 strike、现价 0.5–1.5 倍区间合计**（`/greek-exposure/strike`）= 原始回测 `r_dex_trap24.py` 的口径，比网页整链口径和回测更齐。
- cache（`cache/<T>.json`）的 px/gd/dp 都齐到 11-30（API 版 11-30 17:20 收盘后写的，20:00 才切网页），12-01 接着取没有空档；11-30 的 gd 现场 API 重算与 cache 完全一致（AMD 对过），口径没被网页整链污染。
- 每日 `update()`：每只取 OHLC(1M/30)、暗池分价(date=D)、`greek-exposure/strike`(date=D)、options-volume(30)；~299 只 × 4 ≈ 1,200 请求/天（日配额 40k）。IVR 另算（见规则 5）。
- **日K只取正常盘**（2026-12-02 修）：UW `ohlc/1d` 每天给三行（`market_time` = pr 盘前 / r 正常盘 / po 盘后，新日期在前），`limit` 按行算。`daily_bars()` 只留 r 那行，`timeframe=1M&limit=90` ≈ 22 个交易日。之前按日期覆盖，取到哪行算哪行：11-30、12-01 存的还是正常盘（AVGO、APH、TSM 的开仓价对得上），12-02 17:20 那次 299 只的 11-18 → 12-02 全成了盘后那行 → TSM 11/27 盘后「开 353.66 收 352.83」被当成第 1 天赚了就走，发了假的 📒（正常盘是开 352.64 收 353.34，还没赚）。修好后 12-02 重跑一遍，state 改回来，旧 state 在 `state/state.json.bak_20261202_pre_fix`。SPY 大盘强那一项同样只取 r。
- 下面「## 数据来源：UW 网页」是旧网页版说明，留作 `--web` fallback 的参考。

## 数据来源：UW 网页（旧，`--web` fallback；ZZ 2026-11-30 20:00「follow claw short」）
- 和 claw-short 一样不用 API token（`API_DISABLED = True`，token 不发）；数据从登录着的 UW 网页取：`workspace-claw-general/uw_web/uwsite.py` = claw-short 的 `uwsf/uwweb.py` 复制过来的，先找 DICloak 里的 UW 页面，没有就用 Mac 上 Chrome 的 Zoey profile；没有 UW 页面就在后台开 `robots.txt`，取完就关
- 每天收盘后：299 只各取网站的每日 GEX/DEX（`/api/gex/<T>?timespan=1m`，并进 `cache_site/gex_<T>.json`，存了 5 年）→ 在网站数上找事件 → 只给事件票、在盯的预警票、没平的空单取：日K（`/api/companies/<T>/get_historical_prices`，开高低收和 API 一样）、暗池价位（`/api/flow/dark/price_levels/<T>?day_range=0..4`，相减得单日）、期权成交额（`/api/market_state_all/<T>`）、正常盘成交量（5 分钟K `ticker_candles_by_range/<T>/5m/v3` 加总）、财报（`/api/calendar/catalysts`）、21 天暗池重心（`day_range=20`）。一天约 300–330 个请求，20 秒左右
- 开盘前否决：`/api/oi_changes/chains?ticker_symbol=<T>&order=oi_diff_plain&sort_direction=desc&limit=50&date=<D>`，和 API 的 oi-change 同一批行（TSM、APH 两笔 61 天重算：否决结论一样，确认日金额 TSM 相同、APH 差 0.3%）
- **GEX/DEX 口径变了**：网站没有回测用的「按 strike 的日终 GEX」（API `/greek-exposure/strike`，取现价 0.5–1.5 倍区间合计），只有整条链的每日合计（= API `/greek-exposure`）。重放 `~/olivia_extract/bt/r_dex_trap_site.py`（判定标准跑之前写好）：确认后做空 113 笔，每笔 +0.88%，83% 赚，比随机多 +0.99 [+0.37, +1.57]（原来 API 132 笔 +1.08%、+1.24）；期权主导 46 笔 +1.88%（原 +2.25%）；两边都有的 99 笔。规则不变，只换数据
- 当天涨没涨、收盘跌没跌破，用网站日K的收盘价（网站每日 GEX 行里的 close 收盘后多久更新还没实测）
- 「期权主导」比例的股票成交量：API 的正常盘量含集合竞价，网站 5 分钟K加总少 0–10%，所以比例会略高一点；网站日K的成交量含盘前盘后（多 5–80%），不用
- Chrome 没开、或者没有 Zoey 的窗口：脚本自己用 Zoey profile 打开 UW 的 robots.txt 页面（`open -g -n -a "Google Chrome" --args --profile-directory=…`，Chrome 没开就顺便启动它），取完把这个页面关掉，原来在前面的程序切回前面（ZZ 2026-12-01「你自己打开不行吗」）。Zoey 已有窗口时这一步只是在那个窗口里加一个标签页，2026-12-01 实测：取完窗口和标签页和原来一样
- 网页还是拿不到（Zoey 的 UW 登出了等）：当晚 21:20 那次发 ⚠️，其余几次不发；开盘前那个 09:10 以后才发 ⚠️
- 换的时候：11/27 已经发过的 6 个预警（DELL APP HUT AMZN TXN APH，API 算的 core）写进 `state.json` 的 watch，12/01、12/02 照常看收盘；TSM 空单照常。旧版本 `dex_trap_monitor.py.bak_20261130_api`，旧 state `state/state.json.bak_20261130_pre_site`

## 规则（和回测一样）
1. 事件日：当天上涨，净 DEX > 0，DEX 单日增幅在过去 250 天的前 5%，净 GEX 由负转正
2. trap：2 天暗池重心没比 5 天重心高 1% 以上 → ⚠️ 预警
3. 3 个交易日内收盘跌破事件日 5 天暗池 core 下沿 → 🔻 做空信号，次日开盘空
4. 出场按期权主导分开（ZZ 2026-11-30「那你应该在监控里区分，非期权主导和期权主导的」）：
   - 期权主导（20 天期权成交额 / 股票成交额 ≥ 0.032）：赚了就走，5 天内第一次收盘赚钱就平，否则第 5 天收盘平（回测 57 笔每笔 +2.25%）
   - 非期权主导：止盈 = 事件日前 10 天最低收盘（起涨点，挂单碰到就平）；止损 = 收盘回到当天 21 天暗池重心之上，次日开盘平；最多 10 天；起涨点不在进场价下方的改用赚了就走（回测 64 笔每笔 +0.64%，赚了就走 +0.05%）。回测 `~/olivia_extract/bt/r_dex_trap_tpsl.py`
   - 📒 平仓时两种出场的结果都写，主出场在前
5. 否决（ZZ 2026-11-30「亏钱的笔，能不能用别的条件否决它们」；回测 `~/olivia_extract/bt/r_dex_trap_veto.py`，8 个候选里两批都成立的只有这条）：确认日有大量 call 跟进（新开仓 call 成交额 ≥ 前 60 天中位 2 倍且 ≥ $1M）→ ⛔。UW 第二天 ~06:45 才发布确认日的 OI 变化，所以由 `--morning`（开盘前）判断；收盘后的信号只写「明早查」。提示（不否决）：大盘强（SPY 在 50 天线上且 20 天上涨）。
   - **⛔ 怎么说（ZZ 2026-12-02，在 ⛔TSM 平仓下面：「我觉得可以继续观察，你可以说赚了就走」）**：期权主导的 ⛔ 不再说「不建议做」，改成「继续观察，要做就赚了就走」；非期权主导的 ⛔ 还是「只记账不建议做」。`veto_line()` / `veto_hint()`。依据 `~/olivia_extract/bt/r_dex_trap_veto_exits.py`（结果 `res_dex_trap_veto_exits.txt`）：被否决的 20 笔里，期权主导 9 笔用赚了就走每笔 +0.41%、8 笔赚、最差 UPST −8.8%（止盈止损 −1.43%）；非期权主导 11 笔用赚了就走 −2.14%、止盈止损 −0.86%，两种都亏。出场逻辑没改（期权主导本来就是赚了就走）。
   - **不要给 trap 加高-IVR / squeeze 否决（ZZ 2026-12-01）**：trap 里 IVR 和核心做空反着来。`~/olivia_extract/bt/r_trap_sharpen.py`（判定先写好）把 205 笔确认做空按 IVR 分：**IVR≥80 是最好的一档，每笔 +1.78%、91% 赚（35 笔）**；IVR<80 +0.53%；不加区分器 +0.91%、84% 赚。原因：trap 是期权把价拉上去、暗池不跟 → 破位，IVR 高 = 期权吹的泡破得更狠；核心做空里高 IVR = 空头挤进极端被逼空，正相反。真负G（netGEX<0）+1.04 略好于弹簧 +0.77，两组都正，也不当门槛。图 `claude.ai/artifact/1FuEq3s2x8xGha7nCPxQKC`（含 35 笔逐笔）。
   - 信号/预警行现在标 IVR（ZZ 2026-12-01「api 不是有了吗」）：站点每日 GEX 只有 gex/delta/charm/vanna + close、**没有 IV**，所以 **IVR 这一项单独从 API 取**（`ivr()` → `/api/stock/{T}/volatility/realized`，取 `implied_volatility`，过去 250 天分位；缓存 `cache_iv/`），其余数据全走网页。口径 2026-12-01 和回测核对过（TSM 11-16=84、GLW 7-13=99、PANW 4-10=89）。信号行标「确认日 IVR」、高 IVR 加一句「trap 最好的一档、不否决」；预警行标「事件日 IVR」（不加注）。API 取不到时该行就不显示 IVR，不影响信号。
6. 旧版本备份 `dex_trap_monitor.py.bak_20261130`
6. 未来 7 个日历日内有财报的事件不报（周一刷新财报日期）

## 回测数字（2026-11-30）
新事件 74 笔（2024-08 → 2026-05，之前没看过）：每笔 +0.79%，82% 赚，比随机做空多 +1.11 [+0.24, +1.90]；期权主导 32 笔 +2.18%，非期权主导 31 笔 −0.73%。
不等跌破 core、事件第二天就空：和随机一样。

## MenthorQ 的 GEX/DEX 回测（ZZ 2026-12-03「先回测看看」）：不换，继续用 UW
起因：ZZ 12-03 跟 claw-short 说「以后gex dex vex用menthorq取的，不要用uw api的」；trap 搬过来时问 ZZ 要不要也换，ZZ「先回测看看」。
- 脚本 `~/olivia_extract/bt/r_dex_trap_mq.py`（结果 `res_dex_trap_mq.txt`，逐笔 `res_dex_trap_mq_trades.json`），MenthorQ 数据 `mq_gexdex/`（`mq_gexdex_fetch.py`，`/metrics/{T}/gex-dex/eod?limit=365`，经 DICloak 里的 MenthorQ 标签页，6 只一批）。判定标准跑之前写在脚本开头
- MenthorQ 每只最多给 365 个交易日（2025-06-23 → 2026-12-02），翻页参数都不管用；299 只里 21 只没有数据。规则要 150 天历史，所以只能比 2026-01-27 起的 10 个月。两版用同样的 278 只、日K、暗池、期权成交、财报、随机对照，只换 GEX/DEX
- UW（按 strike、现价 0.5–1.5 倍合计）：确认做空 56 笔，每笔 +1.39%，88% 赚，比随机多 +1.23 [+0.68, +1.75] → 过
- MenthorQ（每日净 GEX/DEX 总数）：81 笔，每笔 +0.99%，85% 赚，最差 −29.3%，比随机多 +0.91 [−0.52, +2.10] → 没过 → **判定：不能换**
- 两边同一只、同一个事件日的只有 15 笔（全赚，+2.51%）；只在 UW 41 笔 +0.99%，只在 MenthorQ 66 笔 +0.64%（区间含 0）。MenthorQ 的整链总数在 0 附近来回翻，trap 事件 250 个，UW 154 个
- 跑完以后看的（只作参考）：MenthorQ 输在几笔确认后暴涨的（NBIS 3/6 −29.3%、SNDK 3/30 −20.9%、LITE 3/30 −20.1%），去掉最差 3 笔每笔 +1.92%；7 月起 MenthorQ 49 笔 +2.09%，UW 27 笔 +1.60%；带止损（收盘高过信号日最高价，次日开盘平）两边都过：MenthorQ +1.07% [+0.13, +1.87]，UW +0.79% [+0.15, +1.41]
- 以后：MenthorQ 一直留最近 365 天，过两三个月用同一个脚本再跑，只看 12-03 以后的新事件再定
- **ZZ 2026-12-03 02:09（#key-k，看完结果）：「那你还是用uw api吧」** → 定了：trap 的 GEX/DEX 用 UW API（`/greek-exposure/strike`，现价 0.5–1.5 倍合计），不跟 claw-short 扫描那条「GEX/DEX 只用 MenthorQ」

## 检查
`python3 dex_trap_monitor.py --replay`：2026-11-30 回放 137 个确认，回测的 132 个全部对上；多的 5 个 = 新那批票 2 个 + 回测截止后的 AVGO 11-20、APH 11-24、TSM 11-25（种子时放进了未平空单）。
`DEX_TRAP_DATE=YYYY-MM-DD python3 dex_trap_monitor.py --dry`：按某天跑一遍，不改 state。

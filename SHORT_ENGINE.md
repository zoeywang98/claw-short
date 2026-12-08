# SHORT_ENGINE.md — 做空规则（v3 · 2026-10-18）

只保留回测里准的 4 条做空规则（ZZ 2026-10-18："只保留这 4 个 rule"）。
依据：9/25–10/16 共 368 份收盘报告的规则回测（`analysis_data/backtest-2026-10-18/`）。
- 胜率 = 之后跑输名单 23 只等权平均的比例。
- 1 天胜率都在 50% 左右，优势在 3–5 个交易日。
- 限制：只有 16 天、一个行情阶段，样本攒多了要重算。

## 共同前提：收盘跌破 2D 暗池重心

四条都要求收盘跌破 2D 暗池重心。没跌破的票，不管别的信号怎样，一律不做空。
- 2D 暗池重心 = `darkpool_levels.windows.2D.centroid_top8`：最近 2 个交易日 dark 量最大的 8 个价位，按 dark 量加权的中心。
- 收盘 = `price.derived.close`。
- 回测对照：跌破 2D 重心但一条规则都没命中的票，3 天只有 45% 跑输平均，没有优势。

## 4 条规则（命中任一条 = 做空）

**规则 1 · 挤仓名单跌破 2D 重心**：3 天胜率 83%，5 天 87%（29 / 23 次）
- SI ≥ 10% float，或 SVR 连日 ≥ 55%；
- 且 DTC ≤ 2，或最近三期 DTC 逐期上升；
- 且 |收盘 − gamma flip| ≤ 3%（flip 用 MenthorQ 的 HVL，`template_inputs.dealer.gamma_flip.hvl`；2026-12-03 以前用的是 UW `gex_levels.latest` 的 vol 口径，MenthorQ 没拉到时还用它，见"数据与纪律"）；
- 且收盘跌破 2D 重心。

**规则 2 · 负 gamma 跌破 2D 重心**：3 天 84%，5 天 73%（19 / 11 次，样本小）
- MenthorQ 的 net GEX < 0（`template_inputs.dealer.totals.net_gex`；2026-12-03 以前用的是 UW `greek_exposure.today.net_gamma`，MenthorQ 没拉到时还用它，见"数据与纪律"）；
- 且收盘跌破 2D 重心；
- 且不在 IV>RV 高位。

**规则 3 · 拥挤跌破 2D 重心**：3 天 70%，5 天 79%（54 / 43 次）
- SI ≥ 10% float，或最新一天 SVR ≥ 55%；
- 且收盘跌破 2D 重心。
- 规则 1 是规则 3 里最强的一组，同时命中就都写。

**规则 4 · 派发信号跌破 2D 重心**：3 天 75%，5 天 76%（52 / 37 次）
- 下面任一成立：
  - **派发确认**：1M > 1W > 2D 重心逐级下移，且价格失守高位，即跌回 DP core 下方、回踩站不回去（1M / 1W / 2D = `darkpool_levels.windows` 的 `centroid_top8`）；
  - **派发指纹**：DP 量大但价位不上迁；call 写在 bid；call OI 平 / 降，或 put OI 增；IV 平 / 压缩；
  - **flow 偏空**：按 ask / bid 意图净额，put 在 ask 买入、call 在 bid 卖出占优（看期权 flow 的 side，不按 call / put 计数）；
  - **put 被买**：`template_inputs.options.directional.net_put_premium` > 0（UW 全日净 put premium 减去方向未确认和多腿大单的净额）；
- 上面三项里的期权成交只算方向可读的，见"定义 · 期权成交的 condition"（2026-12-02）；
- 且收盘跌破 2D 重心；
- 且不在 IV>RV 高位。

## 定义

- **IV>RV 高位** = `iv_rv` 最后一天 IV30 > RV21，且 `screener.iv_rank` ≥ 50。回测里这类票 5 天 74% 跑赢平均，所以规则 2、4 要排除。
- **SI** = `short_interest.latest.si_float`（FINRA 双月结算，标 as-of 和滞后天数）。
- **DTC** = `short_interest.series` 的 `days_to_cover`。
- **SVR** = `short_volume` 的 `short_volume_ratio`（T+1）。
- Finviz 的 SI 只作对照，不参与判定。
- **期权成交的 condition**（Olivia 2026-12-02："你读option flow的时候，有区分conditions吗"；"Cross 大单……应该先归入方向未确认的资金流，而不是直接算作看多资金"。ZZ："应该按照olivia的意思改"）：
  - 方向可读，按 ask / bid 读：Regular（`auto`）、Sweep（`isoi`）、单腿竞价（`slan` / `slai`，看成交位置）。
  - 方向未确认，不计入 flow 偏空、put 被买、call 写在 bid：单腿 Cross（`slcn` / `slci`）、多腿 Cross（`mlct`）、带股票腿（`tlet` / `tlat` / `tlct` / `tlft` 等，可能是对冲）、场内（`slft` / `mlft` / `mfsl`）、延迟报告（`late` / `oseq`）。
  - 多腿（`mlet` / `mlat` / `mesl` / `masl`）要还原整个策略才能读，也不计入。Olivia 的表里只列了多腿 Cross，这一条是按同一个道理加的。
  - 次日 OI 只说明开仓还是平仓，不说明方向（Olivia："OI Confirmation ≠ Direction Confirmation"）。
  - 方向未确认的大单另外按 Olivia 的表看四样，只描述、不计入方向：OI Change → 开仓 / 平仓（盘前确认）；Bid-Ask + Trade Conditions → 谁主动（上面的分类）；IV Change + Skew Change → 波动率供需（这一档在成交前 60 分钟、后 60 分钟的 IV；call skew = 同到期虚值 call 的 IV 减去平值那一档的 IV）；Strike、Expiry、Size、Timestamp → Spread / Roll / Standalone（同一秒有没有别的合约配对成交）。再加她同一天说的"不单单看次日OI,还需要看IV,和call skew，以及后续订单是不是acend buy"：后续同类订单 = 这笔之后 UW 在同一类型、同 strike（或同到期且 strike 相差 10% 以内）上报的 Ascending Fill 买入 / Descending Fill 卖出，只报条数。60 分钟、1 秒、配对至少一半张数、IV 和 skew 变化不到 1 个点算不变、成交价在买卖价差靠外的三分之一才算靠近 ask / bid、同到期只算 strike 相差 10% 以内的后续订单，这几个数是我们定的，Olivia 没有给。数据在 `template_inputs.options.unconfirmed.largest`。
  - 数据：每笔成交的 `cond`；`option_trades.aggregates` 顶层只含方向可读的成交，全部成交在 `all_prints`，没计入的在 `not_directional`；`template_inputs.options` 的 `directional` 和 `unconfirmed`。逐笔只有 premium ≥ $5 万的成交；拿不到当天逐笔时（补跑过去的日期）`directional` 就是 UW 全日原值。分类表在 `uw_short_fetch/uwsf/conditions.py`。
  - UW 的全日净 premium 每笔成交最多只计 $200 万（2026-12-03 用全量逐笔核对：GOOGL 11-19 全天 520 分钟逐分钟对上）。从它里面减掉大单时按同样的上限减，`brief.py` 的 `UW_NET_PREMIUM_CAP`。12-02 当晚那次扫描没有封顶，5 只票的数字偏了，正负号都没变。
  - 方向未确认大单的那几项为什么只描述、不下买卖结论（2026-12-03 用 21 天全量逐笔检验 Olivia 的表，`~/olivia_extract/bt_cond/res_tbl.txt`）：在方向已知的 ≥$100 万 call 大单上（买 530 笔、卖 503 笔），后续同类订单的方向与这笔一致的只有 55%，成交前后 IV 是 54%（过半数 IV 基本不变；换 15 分钟窗口是 51%），call skew 和正股 30 分钟没有分辨力，次日 OI 买卖两边都约一半是开仓。用这张表给方向未确认的 call 大单定买卖，之后的股价也没有按表走。样本是 11 月一段下跌行情，IV 是从成交反推的，不是报价 IV。
  - 规则 4 的胜率是按改之前的口径算的。新口径 2026-12-03 回测过（`~/olivia_extract/bt_cond/res_full.txt`）：286 只票 11-02 到 11-24 的全量逐笔（过两道闸的 1,469 个票日），加 bot 自己 28 只票 09-28 到 11-24 的简报（333 个票日）；次日开盘做空、5 天内第一次收盘盈利就走。新口径触发的比旧口径触发的每笔多 0.06%，90% 区间含 0，按预先定的标准分不出好坏。同一时期随便哪天做空胜率也有 81%，样本只有一段下跌行情。UW 的逐笔历史只能下最近 30 天，更长的要靠每天存档。

## 档位与失效

- 命中任一规则 → ✅ 做空，写出命中的规则号；都没命中 → ⚪ 不做空。
- **浅**（ZZ 2026-10-18）：✅ 做空里跌得浅、又是第一天跌破的，标"✅ 做空 · 规则 n · 浅"。
  - 两条同时满足才算浅：收盘在 2D 重心下方不到 2%（跌破深度 = (2D 重心 − 收盘) / 收盘）；前一个交易日收盘还没跌破它自己的 2D 重心。
  - 回测（v3 命中）：浅的 3 天胜率 49%，5 天 68%（35 / 31 次）；其余（跌破超过 2%，或已连续两天在 2D 下方）85% / 81%（39 / 26 次）。
  - 来源：claw-stock CANON F1.5（离现价 ±2% 以内方向未定）和 uw-summary skill 的"趋势仓 > 反转仓"；回测在 `analysis_data/backtest-2026-10-18/repo_rules/`。
  - 浅只是标注，不改命中的规则、失效位和持有。
- 失效：
  - 收盘站回 2D 重心，规则就不再成立；
  - 再收复 1W 重心，空头作废。
- **持有**（ZZ 2026-10-18）：✅ 做空之后一直持有，以开仓那天的 2D 重心为失效位。
  - 结束条件：某天收盘站回失效位，或满 21 个交易日（一个周期）。2026-12-01 从 10 改成 21：Olivia"一般一轮大的浪调整 21个交易日"，ZZ"不是叫你21天一个周期吗"。
  - 持有期间又命中规则不重新计时，也不换失效位；结束那天收盘又命中，就当天重新开空。
  - 持有期间，当天规则不再命中也写"✅ 持有"，不写 ⚪；⚪ 只表示今天不新开空。
  - 回测（10 天版，44 笔）：39% 赚钱，平均每笔赚 4.6%。亏的大多 1–8%，第二天反弹就止损；赚的跌 10–42%。胜率不高，靠大赢家赚钱。
  - 10 天和 21 天对照（2026-12-01，只看信号之后的价格，不算止损）：9/25–10/26 的信号 21 天跑输名单平均 64%，平均落后 6.0 个百分点（10 天是 3.7）；7/22–9/24 两种都在一半左右。脚本 `analysis_data/backtest-2026-10-18/rulebook_all/hold21.py`。

## 数据与纪律

- 数据只用 Unusual Whales：暗池 price-levels、short interest / volume、options-volume、option-trades、iv-rv。GEX / DEX 只用 MenthorQ（ZZ 2026-12-03："以后gex dex vex用menthorq取的，不要用uw api的"）：经 DICloak 里登录着的 MenthorQ 读（`uw_short_fetch/uwsf/menthorq.py`）。MenthorQ 没拉到时用 UW API 的数（ZZ 2026-12-07："mq没有就用uw api"）：`brief.py` 把 2026-12-03 以前的 UW 输入放进同样的字段（flip = gex-levels 的 vol 口径，net GEX = greek-exposure 的 net gamma，墙 = gex-levels 的 OI call / put wall，逐档 = greek-exposure/strike），`template_inputs.dealer.source` 写 uw，报告里标明用的是 UW；UW 也没有时规则 1、2 按不成立处理。规则 1、2 的胜率是用 UW 的 flip / net gamma 回测的，换成 MenthorQ 以后还没有回测（MenthorQ 的 HVL 和 net GEX 有逐日历史：`/gamma-levels/{T}/eod/history`、`/metrics/{T}/gex-dex/eod`，可以补测；逐档数据只有最新一份）。MenthorQ 的 VEX 是 vega exposure（不是 vanna），只有 SPX 这类有分参与者数据的票才有，个股是空的；规则不用 VEX。
- 数字只用数据里出现的；缺数据写"未明确"，缺数据的条件按不成立处理。
- 每个数据标 as-of，SI 标滞后天数。

## 已删除（2026-10-18）

下面这些规则都已删除：🧨 挤仓否决、熔断、量级闸、Trap warning 和吸筹 / 库存转移 / 对冲 / Gamma hedge / Fund rebalance 指纹、IV×RV 的其它读法、dealer 决策表、flow 加减置信、板块轧空 veto、挤压反噬标签、THIN、财报 7 天、caveat 降档。

旧版全文：`analysis_data/backtest-2026-10-18/SHORT_ENGINE.before.md`。

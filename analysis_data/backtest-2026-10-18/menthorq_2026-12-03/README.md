# 规则 1、2 换成 MenthorQ 的回测（ZZ 2026-12-03："你回测看看"）

ZZ 01:19："以后gex dex vex用menthorq取的，不要用uw api的"。扫描从这天起 flip = MenthorQ 的 HVL、net gamma = MenthorQ 的 net GEX。
这里看换源对规则 1、2 有什么影响。

- `fetch_mq.py`：23 只的 MenthorQ 历史（经 DICloak 的 MenthorQ 标签页）→ `mq_hist/<T>.json`。net GEX 每天收盘一份，回到 2025-09；
  HVL 只给最近 30 个交易日（`/gamma-levels/{T}/eod/history?days=` 最大 30，日期参数无效），也就是 10/21 起。NVT、CRVS 在 MenthorQ 没有数据。
- `mq_rules.py` → `mq_rules_out.txt`：rulebook_all 的特征表（7/22–10/26）用每天收盘扫描的 brief 接到 12/02，规则和打分照 `v3_split.py` /
  `rules.stats`（3 / 5 天收盘对收盘，跑输 = 比 23 只等权平均差）。两边在同一套 21 只上比。

结果（2026-12-03 跑）：
- 规则 2：两边 net gamma 正负号 94% 的票日一致，回测几乎一样。7/22–9/24 UW 3D 跑输 42% / 5D 29%，MenthorQ 43% / 30%（都反向）；
  9/25–10/26 UW 70% / 70%，MenthorQ 72% / 69%；10/27–12/02 UW 50% / 50%，MenthorQ 52% / 51%。
- 规则 1：UW 的 vol flip 88% 的票日在收盘价 3% 以内（条件几乎不筛），MenthorQ HVL 和收盘价中位数差 7.8%，只有 23% 在 3% 以内。
  10/21–12/02 UW 触发 32 次（53% / 52%），MenthorQ 4 次（AEHR 11-04、11-12，DELL 10-28，VKTX 11-18）。UW 版全段 7/22–12/02 57% / 53%（n136），
  去掉 flip 条件 58% / 52%（n178）。

ZZ 01:43 "我记得hvl很重要" → 规则 1 继续用 MenthorQ 的 HVL（扫描里已经是这样）。HVL 本身在仅有的 30 天（10/21–12/02，21 只）里：
- 方向（`hvl_test.py` → `hvl_test_out.txt`）：收盘 < HVL 3D 跑输 48% / 5D 51%（n320）；当天跌破 HVL 58% / 56%（n45）；< HVL 且 < 2D 49% / 49%；
  < 2D 但 ≥ HVL 反而 59% / 52%。UW vol flip 的同样读法都在 47–53%。
- 波动（`hvl_vol.py` → `hvl_vol_out.txt`，之后 k 天涨跌幅绝对值 ÷ 该票平均）：< HVL 1D 1.01 / 3D 1.00 / 5D 0.94，≥ HVL 0.98 / 1.01 / 1.08。
- 只有 30 个交易日、一段行情；从 12-03 起每天的 brief 都存 MenthorQ 的 HVL（`menthorq.levels`），攒够了再测。

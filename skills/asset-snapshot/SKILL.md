---
name: asset-snapshot
description: 家庭资产月度盘点。当用户发来各银行/券商账户截图（汇丰中国/汇丰香港/盈立/同花顺/招行/农行等）要求盘点资产、记录净资产、更新资产快照时使用。输入截图→多读员交叉识别→活汇率换算→逐账户明细清单→用户确认→写入 family-finance 的 snapshots。
---

# 家庭资产盘点 - asset-snapshot

把各账户截图核对成一份可信的资产明细，确认后写入 `~/Projects/family-finance/data/finance.db` 的 `snapshots` 表。

**北极星**：净资产环比（每月多存钱）。本 skill 产出的就是那个"存下多少"的真值点。

## 输入 / 输出

- 输入：N 张银行/券商账户截图（用户一次发齐）
- 输出：逐账户明细清单（原币+折CNY）→ 用户确认 → 一条 `snapshots` 记录

## 铁律（这些是踩坑换来的，别绕过）

1. **绝不单读图**：我单独读图会幻觉（曾把盈立读成 74,000 实为 822；把汇丰中国 510,000 读成 300,000）。**必走 3 读员交叉验证 workflow**。
2. **三读员一致 ≠ 正确**：相关性错误会让多人同错（汇丰中国那张就是）。**置信度标 medium/low 的账户，或与用户既往确认值冲突的，必须人工复核**。
3. **汇率必查活值 + 联系汇率校验**：单源/镜像源会给错值（曾误用 HKD 0.9158，真值 0.8648，虚高 6%）。**必跑 `core/fx_rates.py`**，它多源取中位数并用港币联系汇率(USD/HKD∈7.75–7.85)剔脏。
4. **信用卡=负债**：信用卡欠款（汇丰 Pulse、农行等）是欠的钱，**从资产里扣**（银行余额是还款前的当前数，不扣=高估净资产）。但信用卡**还款动作不计入"支出"**（真支出是刷卡那笔，不是还款）。这是两件事。
5. **混币账户逐项折更准**：如汇丰香港顶部 HKD 汇总里嵌了 CNY/USD 子账户，直接折汇总会汇率往返失真。**有 components 就逐项原币直折**。
6. **模型分档**：识别员=sonnet（机械抽取），裁决员=opus（仅冲突时读图推理），数学=脚本。别全用 opus。

## 流程

### 1. 收图、认账户
让用户发齐截图。逐张快速辨认是哪个账户/App（汇丰中国资产配置报告 / 汇丰香港卓越理财 / 盈立证券 / 同花顺A股 / 招行 / 农行 / 存金通…）。**有歧义的图（同名不同页、持仓明细 vs 账户总览）一定问用户认领，别猜归属**。

### 2. 查活汇率
```bash
cd ~/Projects/family-finance && export HTTPS_PROXY=http://127.0.0.1:8118 HTTP_PROXY=http://127.0.0.1:8118
python3 core/fx_rates.py
```
确认 `联系汇率校验=✓通过` 再用。

### 3. 多读员交叉验证（workflow）
用 Workflow 工具跑 `~/Projects/family-finance/workflows/asset_reconciliation.js`，`args` 传：
```json
{ "accounts": [{"key":"汇丰中国","img":"/abs/path.png","hint":"资产配置报告CNY总额"}, ...],
  "fx": {"HKD":0.8648, "USD":6.7765, "CNY":1} }
```
返回每账户共识总额、`review_flags`（需人工复核的账户）、信用卡负债、总资产/净资产。

### 4. 应用规则 + 分类
- 信用卡 → 负债（`credit_card_debt_cny`），从总资产扣
- 复核 `review_flags` 里的账户（置信不足/分歧/混币）；与用户既往确认值（如汇丰中国）冲突时以用户确认为准
- 把各账户/子项归类到 snapshots 字段：
  - `domestic_cash_cny` 境内活期：汇丰中国现金存款 + 招行活钱 + 农行活期
  - `stable_invest_cny` 稳健理财：汇丰中国理财 + 汇丰香港定期
  - `stock_risk_cny` 风险投资：汇丰香港投资服务 + 盈立 + 同花顺 + 黄金(招行+存金通)
  - `hk_ammo_cny` 境外现金：汇丰香港 港元/人民币/美元储蓄
  - 校验：四类之和 ≈ `total_assets_cny`

### 5. 出明细清单给用户
逐账户：原币 + 折CNY + 子项；末尾总资产 / 信用卡负债 / 净资产。标注哪些是机器高一致、哪些是裁决/用户确认。

### 6. 人工确认门（硬性）
**不确认不落库**。问清：除已识别的信用卡外还有无别的未还卡；汇率是否用实时值。

### 7. 落库
```bash
python3 core/update_snapshot.py --date YYYY-MM-DD \
  --total <总资产> --debt <信用卡负债> \
  --cash <境内活期> --stable <稳健理财> --stock <风险投资> --hk-ammo <境外现金> \
  --income 29000 --expense <最近月账单实算> \
  --notes "实拍盘点；活汇率HKD../USD..；信用卡当负债.."
python3 web/export_data.py   # 刷新 PWA 仪表盘
```

## 相关
- 项目：`~/Projects/family-finance/`（README 有全貌）
- 脚本：`core/fx_rates.py`(活汇率) · `workflows/asset_reconciliation.js`(核对) · `core/update_snapshot.py`(落库) · `web/export_data.py`(刷新)
- 记忆：`project_family_finance`

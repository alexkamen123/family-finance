---
name: asset-allocation
description: 家庭资产配置分析与再平衡。当用户要分析资产配置、做配置体检/再平衡、问"现在该怎么配/钱该投哪"、季度或半年度财务复盘时使用。基于 family-finance 最新资产快照，联网研究当前宏观，三套配置哲学并行出方案，对抗校验约束，综合成配置报告与可执行再平衡清单。
---

# 家庭资产配置分析 - asset-allocation

为卡子家庭做资产配置体检 + 再平衡建议，把"看清资产"升级到"指导投资与储蓄"。配套 [[asset-snapshot]]（先盘点出快照，再用本 skill 分析）。

**触发**：资产配置分析/体检/再平衡、"钱该投哪/现在该怎么配"、季度半年度复盘、市场大变后复盘。

## 方法（这套是踩出来的，别简化）

**联网宏观 + 三哲学并行 + 对抗校验**，跑 `~/Projects/family-finance/workflows/asset_allocation_analysis.js`：
1. **宏观研究**（opus，联网）：查**当前**真实利率/美股港股A股/汇率（模型知识会过时，必须 WebSearch 实查，绝不靠记忆编数字）
2. **三套配置哲学并行**（opus×3）：流动性优先 / 平衡增值 / 长期复利，各出目标配置+再平衡动作
3. **对抗校验**（opus）：审约束（50万门槛/备用金/新生儿流动性）+ 选最优 + 嫁接其余精华 + 硬性风险
4. **主循环综合**：综合三方案+校验，产出配置报告（7 维）

模型分档：全是深推理→opus；本 skill 无机械任务可降档。

## 7 维分析框架

1. 现状配置（四大类占比 + 流动性分层）
2. 宏观环境（联网实查当前）
3. 目标配置（基于生命阶段 + 宏观）
4. 偏离分析（现状 vs 目标）
5. 硬约束校验
6. 再平衡动作 + 卡门智投/退休保平安联动
7. 对北极星贡献（每年多赚/多存，分确定性 vs 期望值）

## 卡子家的硬约束（每次必带，违反即否决方案）

- **🔴 汇丰中国 ≥50万门槛**：保卓越理财。当前缓冲极薄，所有大额支出/转出**一律走非汇丰账户**，并优先把缓冲垫到 3-5 万。
- **🔴 备用金底线 200,000**（汇丰内 ≥150K）：新生儿家庭刚性流动性，绝不为冲权益挪薄。
- **🔴 芯片四重叠加敞口**：港股恒科ETF + VOO/QQQM内含 + 汇丰直持NVDA + 盈立NVDA/MU。实际AI敞口远高于账面，**停加仓单股，只增宽基稀释**。
- **🔴 永不梭哈**：权益爬升只靠每月定投（卡门智投 500USD），回踩才加码，绝不一次性砸现金追高。
- **生命阶段**：宝宝 2026-04-13 生、过敏未确诊、收入单点依赖户主A → 安全优先于增值，权益封顶约 15%。

## 流程

1. 取最新资产快照（`snapshots` 最新一条 + 各账户明细），组装数据 payload
2. 跑 `core/fx_rates.py` 拿活汇率（写进 payload）
3. Workflow 跑 `workflows/asset_allocation_analysis.js`，`args` 传家庭数据 payload（见脚本注释格式：allocation/accounts/constraints/household/prior_plan/fx）
4. 读 workflow 输出（macro/proposals/critique），主循环综合成报告
5. 报告存 `资产配置分析_YYYY-MM.md`，呈现给用户
6. 把"回踩加码"等可规则化的建议，考虑写进 `analysis/alert_engine.py`

## 联动

- **[[asset-snapshot]]**：先盘点出快照，本 skill 才有数据分析
- **卡门智投**（[[project_finance_agent_automation]]）：已 launchd 自动化的美股宽基定投，是"权益风险"类的唯一执行引擎，不另起炉灶
- **退休保平安**（[[project_retirement_peace]]）：极简定投+压舱股，权益内单独打标签长期锁定，不参与季度卖出

## 产物
- 报告：`~/Projects/family-finance/资产配置分析_YYYY-MM.md`
- 脚本：`workflows/asset_allocation_analysis.js`
- 记忆：[[project_family_finance]]

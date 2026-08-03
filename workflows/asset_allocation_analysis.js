export const meta = {
  name: 'asset-allocation-analysis',
  description: '家庭资产配置分析：宏观研究(联网) + 三套配置哲学并行出方案 + 对抗校验约束',
  phases: [
    { title: '研究', detail: '联网查2026-06宏观/利率/市场环境', model: 'opus' },
    { title: '方案', detail: '三套配置哲学并行设计目标配置与再平衡', model: 'opus' },
    { title: '校验', detail: '对抗校验约束/流动性/数字一致性', model: 'opus' },
  ],
}

const D = JSON.stringify(args, null, 2)

const MACRO_SCHEMA = {
  type: 'object', additionalProperties: false,
  properties: {
    rate_env: { type: 'string', description: '美联储/美元利率、香港利率、境内利率 当前环境(2026-06)' },
    equity_env: { type: 'string', description: '美股(标普/纳指)、港股、A股 当前位置与情绪' },
    fx_env: { type: 'string', description: 'USD/CNY、HKD/USD 走势与预期' },
    implications: { type: 'array', items: { type: 'string' }, description: '对该家庭持仓(VOO/QQQM/港股/美元定期/理财/黄金)的具体影响' },
    key_facts: { type: 'array', items: { type: 'string' }, description: '关键数据点(逐条,带数值)' },
    confidence: { type: 'string', enum: ['high', 'medium', 'low'] },
  },
  required: ['rate_env', 'equity_env', 'fx_env', 'implications', 'key_facts', 'confidence'],
}

const PROPOSAL_SCHEMA = {
  type: 'object', additionalProperties: false,
  properties: {
    lens: { type: 'string' },
    target_allocation_pct: { type: 'object', additionalProperties: false, properties: {
      现金活期: { type: 'number' }, 稳健理财: { type: 'number' }, 权益风险: { type: 'number' }, 境外配置: { type: 'number' } },
      required: ['现金活期', '稳健理财', '权益风险', '境外配置'] },
    rationale: { type: 'string', description: '为何这样配,结合生命阶段(新生儿)与宏观' },
    rebalancing_actions: { type: 'array', items: { type: 'string' }, description: '具体可执行动作(金额/标的/时点)' },
    karmen_link: { type: 'string', description: '与卡门智投(美股宽基定投)如何衔接' },
    retirement_link: { type: 'string', description: '与退休保平安(极简定投+压舱股)如何衔接' },
    expected_annual_gain_cny: { type: 'string', description: '相对现状预计每年多赚/多存(粗估,带假设)' },
    risks: { type: 'array', items: { type: 'string' } },
  },
  required: ['lens', 'target_allocation_pct', 'rationale', 'rebalancing_actions', 'karmen_link', 'retirement_link', 'expected_annual_gain_cny', 'risks'],
}

const CRITIQUE_SCHEMA = {
  type: 'object', additionalProperties: false,
  properties: {
    constraint_violations: { type: 'array', items: { type: 'string' }, description: '各方案是否违反50万门槛/200K备用金/新生儿流动性' },
    liquidity_risk: { type: 'string', description: '新生儿家庭流动性是否够' },
    best_lens: { type: 'string', description: '最适合该家庭现阶段的一套,并说明' },
    graft_ideas: { type: 'array', items: { type: 'string' }, description: '从其余方案该嫁接过来的好点子' },
    hard_warnings: { type: 'array', items: { type: 'string' }, description: '必须提醒用户的硬性风险' },
  },
  required: ['constraint_violations', 'liquidity_risk', 'best_lens', 'graft_ideas', 'hard_warnings'],
}

phase('研究')
const macro = await agent(
  `你是投资研究员。用 WebSearch/WebFetch 联网查 **2026年6月** 的真实宏观与市场环境(你的训练知识可能过时,务必查实时)。
重点查并填入结构化输出：
- 美联储基准利率/美元利率现状、香港 HIBOR/港元利率、中国境内存款利率
- 美股标普500/纳指当前点位与情绪、港股恒指/恒科、A股
- USD/CNY 与 HKD/USD(联系汇率)走势
- 对这个家庭持仓的具体影响(他们持有 VOO/QQQM/英伟达/港股恒科ETF/美元定期3.1%/境内灵活理财/黄金)
家庭资产数据(供你理解持仓)：\n${D}
绝不编造数字,查到什么填什么,不确定标 low。`,
  { label: '宏观研究(联网)', phase: '研究', schema: MACRO_SCHEMA, model: 'opus' })

phase('方案')
const lenses = [
  '流动性优先：新生儿家庭安全垫第一，权益小步提升，现金/稳健为底',
  '平衡增值：在守住备用金与门槛前提下，把睡觉的现金挪向稳健+适度权益，年化最大化',
  '长期复利：拉长到退休视角，权益比例显著提高(定投纪律)，短期波动可承受',
]
const proposals = (await parallel(lenses.map(l => () =>
  agent(`你是资产配置战略顾问，按【${l}】这套哲学，为这个家庭设计目标配置与可执行再平衡。
家庭数据：\n${D}
宏观研究结论：\n${JSON.stringify(macro)}
要求：① 目标配置四大类百分比(现金活期/稳健理财/权益风险/境外配置,合计100) ② 具体再平衡动作(金额/标的/时点,务必尊重汇丰50万门槛和200K备用金) ③ 与卡门智投(已自动化美股宽基定投)、退休保平安(极简定投+压舱股)如何衔接 ④ 相对现状预计每年多赚/多存(粗估带假设) ⑤ 风险。
现状权益仅8%极度保守,这是核心矛盾,但新生儿家庭要流动性——在你这套哲学下权衡。`,
    { label: `方案:${l.slice(0, 4)}`, phase: '方案', schema: PROPOSAL_SCHEMA, model: 'opus' })
))).filter(Boolean)

phase('校验')
const critique = await agent(
  `你是簿记总监兼对抗校验员。三套配置方案如下，请严格审查：
家庭数据：\n${D}
三套方案：\n${JSON.stringify(proposals)}
逐一检查：① 是否违反汇丰中国≥50万门槛(当前510,000缓冲仅10,000)/200K备用金/新生儿流动性需求 ② 新生儿家庭流动性是否够(突发医疗/育儿) ③ 哪套最适合现阶段并说明 ④ 从其余两套该嫁接哪些好点子 ⑤ 必须警示用户的硬性风险(集中度/汇率/门槛击穿)。
默认对激进配置持怀疑,新生儿家庭安全优先。`,
  { label: '对抗校验', phase: '校验', schema: CRITIQUE_SCHEMA, model: 'opus' })

return { macro, proposals, critique }
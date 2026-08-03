// 家庭资产截图核对 workflow（可复用）
// 输入 args = { accounts: [{key, img, hint}], fx: {HKD, USD, CNY:1} }
// 输出：每账户三读员共识(sonnet)、冲突上 opus 裁决、确定性汇率换算(rollup + 逐项两种口径)
//
// 模型分档：识别=sonnet（机械抽取），裁决=opus（仅冲突，读图+推理判定），数学=脚本。
// 教训固化：单读图会幻觉→3读员共识；三读一致≠对→置信度标记；混币账户→逐项折更准。

export const meta = {
  name: 'asset-reconciliation',
  description: '家庭资产截图多读员交叉验证(sonnet)+opus冲突裁决+确定性汇率换算',
  phases: [
    { title: '识别', detail: '每账户3个sonnet识别员独立读数', model: 'sonnet' },
    { title: '裁决', detail: '读数分歧账户由opus读图推理判定', model: 'opus' },
  ],
}

const ACCOUNTS = (args && args.accounts) || []
const FX = Object.assign({ CNY: 1, HKD: null, USD: null, UNKNOWN: null }, (args && args.fx) || {})
if (!ACCOUNTS.length) throw new Error('args.accounts 为空：需传 [{key,img,hint}]')

const READ_SCHEMA = {
  type: 'object', additionalProperties: false,
  properties: {
    account_label: { type: 'string', description: '截图顶部账户/App名' },
    account_total: { type: ['number', 'null'], description: '总资产/总市值数字；有"证券市值"+"现金余额"则填其和；看不清填null' },
    currency: { type: 'string', enum: ['CNY', 'HKD', 'USD', 'UNKNOWN'] },
    components: { type: 'array', items: { type: 'object', additionalProperties: false, properties: { name: { type: 'string' }, value: { type: 'number' }, currency: { type: 'string' } }, required: ['name', 'value', 'currency'] }, description: '各子账户/持仓 名称+金额+币种' },
    liabilities: { type: 'array', items: { type: 'object', additionalProperties: false, properties: { name: { type: 'string' }, value: { type: 'number' }, currency: { type: 'string' }, is_credit_card: { type: 'boolean' } }, required: ['name', 'value', 'currency', 'is_credit_card'] }, description: '负债，信用卡标 is_credit_card=true' },
    verbatim_numbers: { type: 'array', items: { type: 'string' }, description: '屏上所有可见金额逐字抄' },
    confidence: { type: 'string', enum: ['high', 'medium', 'low'] },
  },
  required: ['account_label', 'account_total', 'currency', 'components', 'liabilities', 'verbatim_numbers', 'confidence'],
}
const ADJ_SCHEMA = {
  type: 'object', additionalProperties: false,
  properties: {
    account_total: { type: ['number', 'null'] },
    currency: { type: 'string', enum: ['CNY', 'HKD', 'USD', 'UNKNOWN'] },
    reason: { type: 'string', description: '谁看错了、看的是哪个数字、正确值依据' },
    confidence: { type: 'string', enum: ['high', 'medium', 'low'] },
  },
  required: ['account_total', 'currency', 'reason', 'confidence'],
}

function readPrompt(acc, i) {
  return `你是家庭资产截图识别员#${i + 1}，精确读取一张银行/券商App截图。
用 Read 工具打开图片：${acc.img}
只读图上**实际显示**的内容；绝不推测、编造、脑补不存在的持仓或数字。
填：account_label、account_total(总资产；有"证券市值"和"现金余额"则填其和；银行填"总资产")、currency、components(每个子账户/持仓 名称+金额+币种)、liabilities(信用卡标is_credit_card=true)、verbatim_numbers(屏上所有金额逐字抄)、confidence。
两人家庭资产核对，错一个数字整张表失真，宁可标null/low也绝不猜。
该账户大致是：${acc.hint || '(未提示)'}。仅帮定位，一切以图为准。`
}
function adjPrompt(acc, reads) {
  const lines = reads.map((r, i) => `  #${i + 1}: total=${r.account_total} ${r.currency} (${r.confidence}) 逐字=[${(r.verbatim_numbers || []).join(', ')}]`).join('\n')
  return `你是资产核对裁决员。3名识别员对同一截图总额读数不一致，请亲自判定。
用 Read 打开：${acc.img}
账户：${acc.key}（${acc.hint || ''}）
各读数：\n${lines}
仔细核对图片，判定正确 account_total 与 currency，reason里说明谁看错了什么。绝不编造，以图为准；看不清填null标low。`
}

function tol(a) { return Math.max(1, Math.abs(a) * 0.005) }
function consensus(nums) {
  const xs = nums.filter(n => typeof n === 'number' && !isNaN(n))
  if (!xs.length) return { val: null, agree: false, spread: 0 }
  let best = [], bc = 0
  for (const a of xs) { const g = xs.filter(x => Math.abs(x - a) <= tol(a)); if (g.length > bc) { bc = g.length; best = g } }
  return { val: best.reduce((s, b) => s + b, 0) / best.length, agree: bc >= 2 && bc >= Math.ceil(xs.length / 2), spread: Math.max(...xs) - Math.min(...xs) }
}
function majCur(reads) { const v = {}; reads.forEach(r => v[r.currency] = (v[r.currency] || 0) + 1); return Object.entries(v).sort((a, b) => b[1] - a[1])[0]?.[0] || 'UNKNOWN' }
function cny(val, cur) { const f = FX[cur]; return (val != null && f != null) ? Math.round(val * f * 100) / 100 : null }

phase('识别')
let recs = await parallel(ACCOUNTS.map(acc => async () => {
  const reads = (await parallel([0, 1, 2].map(i => () => agent(readPrompt(acc, i), { label: `读:${acc.key}#${i + 1}`, phase: '识别', schema: READ_SCHEMA, model: 'sonnet' })))).filter(Boolean)
  return { acc, reads, c: consensus(reads.map(r => r.account_total)) }
}))

phase('裁决')
recs = await parallel(recs.map(rec => async () => {
  if (rec.c.agree || !rec.reads.length) return { ...rec, adj: null }
  const adj = await agent(adjPrompt(rec.acc, rec.reads), { label: `裁决:${rec.acc.key}`, phase: '裁决', schema: ADJ_SCHEMA, model: 'opus' })
  return { ...rec, adj }
}))

// 确定性汇总
const out = recs.map(({ acc, reads, c, adj }) => {
  const total = adj ? adj.account_total : c.val
  const currency = adj ? adj.currency : majCur(reads)
  const rollup_cny = cny(total, currency)
  // 逐项折（混币账户更准）：取置信最高的一份 components
  const comps = (reads.find(r => r.confidence === 'high') || reads[0] || {}).components || []
  const comp_cny = comps.length ? Math.round(comps.reduce((s, x) => s + (cny(x.value, x.currency) || 0), 0) * 100) / 100 : null
  const mixed = (comp_cny != null && rollup_cny != null && Math.abs(comp_cny - rollup_cny) > rollup_cny * 0.005)
  const cc = reads.flatMap(r => r.liabilities || []).filter(l => l.is_credit_card)
  // 信用卡去重（多读员会重复报同一张）
  const ccUniq = [...new Map(cc.map(l => [l.name + l.value + l.currency, l])).values()]
  return {
    key: acc.key, source: adj ? 'opus裁决' : '3读员共识',
    total: total != null ? Math.round(total * 100) / 100 : null, currency,
    rollup_cny, comp_cny, use_cny: mixed ? comp_cny : rollup_cny, mixed_currency: mixed,
    agree: c.agree, confidences: reads.map(r => r.confidence), all_totals: reads.map(r => r.account_total),
    adjudication_reason: adj ? adj.reason : null,
    credit_cards: ccUniq.map(l => ({ name: l.name, value: l.value, currency: l.currency, cny: cny(l.value, l.currency) })),
  }
})

const totalAssets = Math.round(out.filter(o => o.use_cny != null).reduce((s, o) => s + o.use_cny, 0) * 100) / 100
const ccDebt = Math.round(out.flatMap(o => o.credit_cards).reduce((s, l) => s + (l.cny || 0), 0) * 100) / 100

return {
  fx_used: FX, rule: '信用卡=负债(从资产扣)；还款动作不计入支出',
  models: { 识别: 'sonnet', 裁决: 'opus(仅冲突)' },
  accounts: out,
  total_assets_cny: totalAssets,
  credit_card_debt_cny: ccDebt,
  net_worth_cny: Math.round((totalAssets - ccDebt) * 100) / 100,
  review_flags: out.filter(o => !o.agree || o.confidences.includes('medium') || o.confidences.includes('low') || o.mixed_currency)
    .map(o => ({ key: o.key, why: [!o.agree ? '读数分歧' : null, o.confidences.includes('medium') || o.confidences.includes('low') ? '置信不足' : null, o.mixed_currency ? '混币需逐项' : null].filter(Boolean) })),
}

// 月度流水精细分类(LLM两级:大类+子类)，sonnet批量并行。可复用。
// 用法: Workflow({scriptPath:".../classify_month.js", args:{file:"/tmp/xxx_tx.json", count:296}})
// 每条记录需有 id/d/merchant/desc/amt/dir；输出 {items:[{id,大类,子类,confidence}]}

export const meta = {
  name: 'classify-month',
  description: '月度流水精细分类(大类+子类)，sonnet批量',
  phases: [{ title: '分类', detail: 'sonnet批量精细分类', model: 'sonnet' }],
}

const A = typeof args === 'string' ? JSON.parse(args) : (args || {})
const FILE = A.file
const N = A.count
const BATCH = 46
if (!FILE || !N) throw new Error('需 args.file 和 args.count, 收到: ' + JSON.stringify(args))

const TAXONOMY = `大类体系(必须从中选大类)：
- 餐饮：正餐/快餐外卖/饮品咖啡/食材生鲜/烟酒
- 交通：网约车/公共交通/加油停车/长途票务
- 数码电器：手机数码/家用电器/电子配件
- 服饰美妆：服饰鞋包/美妆个护
- 日用百货：超市便利店/家居日用/清洁纸品
- 母婴育儿：奶粉辅食/纸尿裤用品/婴儿医疗/早教托育/玩具
- 医疗健康：门诊医院/药品/体检保健
- 运动健身：健身房/运动装备
- 文教娱乐：订阅会员/书籍课程/影音游戏/旅游酒店/线下娱乐
- 居住通讯：房租/水电物业/话费网费
- 人情社交：红包/转账/礼物
- 缴费税费：税费/规费/罚款
- 黄金珠宝：金饰/纸黄金
- 收入：工资/退款/红包转入/理财收益/报销
- 其他：实在归不进上面的`

const SCHEMA = {
  type: 'object', additionalProperties: false,
  properties: {
    items: { type: 'array', items: {
      type: 'object', additionalProperties: false,
      properties: {
        id: { type: 'string' }, 大类: { type: 'string' }, 子类: { type: 'string' },
        confidence: { type: 'string', enum: ['high', 'medium', 'low'] },
      }, required: ['id', '大类', '子类', 'confidence'],
    } },
  }, required: ['items'],
}

phase('分类')
const batches = []
for (let s = 0; s < N; s += BATCH) batches.push([s, Math.min(s + BATCH, N)])

const results = (await parallel(batches.map(([s, e]) => () =>
  agent(`你是家庭消费精细分类员。用 Read 打开 ${FILE}（JSON数组，每条 id/d/merchant/desc/amt/dir）。
只处理**索引 ${s} 到 ${e - 1}**(含)这段。
${TAXONOMY}
每条结合 merchant+desc+amt 判 大类(从体系选)+子类(简短)+confidence。务必用desc线索：
"麦当劳双人餐"→餐饮/快餐外卖；"贝亲婴儿爽肤露"→母婴育儿/纸尿裤用品；"DeepSeekAPI服务"→文教娱乐/订阅会员；"药品订单"→医疗健康/药品；滴滴"先乘车后付款"→交通/网约车；"老铺黄金 Harbour City(HK)"→黄金珠宝/金饰且子类标"境外"；含"(HK)"的→子类带"境外"；dir=收入→大类"收入"。
打码商户("佛山**店""南桐**店")按desc/金额推断，推不了填"其他"标low。绝不编造，每条都返回，id原样。`,
    { label: `分类[${s}-${e}]`, phase: '分类', schema: SCHEMA, model: 'sonnet' })
))).filter(Boolean)

return { classified: results.flatMap(r => r.items || []).length, items: results.flatMap(r => r.items || []) }

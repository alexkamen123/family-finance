# 交接诊断 · 支付宝 parser 不兼容新版格式 (2026-06-15)

## 现象
- 文件: web/media/支付宝交易明细(20260401-20260531).csv (已复制为 bills_raw/zfb_202604-05.csv, GBK, 3210行, 表头在第5行)
- `python import_bills.py bills_raw/zfb_202604-05.csv --owner 户主B --dry-run`
  → 报 "解析0条" + TypeError: bad operand type for unary -: 'str' (import_bills.py:76 `-r.金额`)
- 直接调 parsers.alipay.parse() → 返回 3204 条, 但:
  - r.收支方向: 104种取值, 0条="支出"/"收入"  (取错列了)
  - r.金额: type=str (如 '42.90'), 应为 float

## 根因
parsers/alipay/__init__.py 按【旧版支付宝CSV列序/索引】映射字段。
本文件是【新版导出格式】, 真实列序:
  COL0交易号 | COL1交易时间 | COL2交易分类 | COL3交易对方 | COL4交易对方账号
  | COL5商品说明 | COL6收/支 | COL7金额 | COL8收付款方式 | COL9收支分类 ...
parser 把 收支方向 读成了 COL2(交易分类), 金额命中COL7但未转float。

## 修复方向
parser 改为【按表头列名定位】而非固定索引:
  收支方向 <- "收/支"列(COL6, 取值 收入/支出/不计收支)
  金额     <- "金额"列(COL7) 经 _parse_amount() 转 float
  商户     <- "交易对方"(COL3); 商品描述 <- "商品说明"(COL5); 交易时间 <- COL1
修完用 --dry-run 核对支出/收入合计再写库。

## 环境注意
本次在 lark bridge 会话内, 终端对中文/多行输出渲染严重损坏(刷屏/截断), 
需用 base64 或 unicode_escape 单行读取; 故未在此会话内改代码。

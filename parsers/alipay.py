"""
支付宝账单解析：CSV，GBK 编码，表头动态定位（实测在第25行附近）。

表头字段：交易时间,交易分类,交易对方,对方账号,商品说明,收/支,金额,
         收/付款方式,交易状态,交易订单号,商家订单号,备注
"""
from __future__ import annotations

import csv
import io
from pathlib import Path

from core.models import Transaction, to_ms, parse_amount
from parsers.base import find_header_row, is_real_transaction, is_valid_status


def parse(path: str | Path, owner: str) -> list[Transaction]:
    """解析一个支付宝 CSV 文件，返回标准记录列表。owner=账单归属方。"""
    raw = Path(path).read_bytes()
    # 支付宝导出为 GBK；个别字段可能有非法字节，errors='ignore' 兜底
    text = raw.decode("gbk", errors="ignore")
    rows = list(csv.reader(io.StringIO(text)))

    h = find_header_row(rows, "交易时间")
    header = [c.strip() for c in rows[h]]
    col = {name: idx for idx, name in enumerate(header)}

    out: list[Transaction] = []
    for row in rows[h + 1:]:
        if not row or len(row) < len(header):
            continue
        get = lambda name: (row[col[name]].strip() if name in col and col[name] < len(row) else "")
        direction = get("收/支")
        if not is_real_transaction(direction):
            continue
        if not is_valid_status(get("交易状态")):  # 跳过交易关闭/失败/退款
            continue
        out.append(Transaction(
            交易时间=to_ms(get("交易时间")),
            商户名称=get("交易对方"),
            商品描述=get("商品说明"),
            金额=parse_amount(get("金额"), direction),
            收支方向=direction,
            分类=get("交易分类"),
            支付方式=get("收/付款方式"),
            交易状态=get("交易状态"),
            交易单号=get("交易订单号").strip(),  # 支付宝订单号末尾常带 tab/空格
            数据来源="支付宝",
            账单归属方=owner,
        ))
    return out

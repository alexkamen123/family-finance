"""
微信支付账单解析：XLSX，表头动态定位（实测在第18行附近）。

表头字段：交易时间,交易类型,交易对方,商品,收/支,金额(元),
         支付方式,当前状态,交易单号,商户单号,备注
交易时间在 XLSX 里可能是字符串或 datetime，两种都处理。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import openpyxl

from core.models import Transaction, to_ms, parse_amount
from parsers.base import find_header_row, is_real_transaction, is_valid_status


def parse(path: str | Path, owner: str) -> list[Transaction]:
    """解析一个微信 XLSX 文件，返回标准记录列表。owner=账单归属方。"""
    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    ws = wb.active
    rows = [list(r) for r in ws.iter_rows(values_only=True)]

    # find_header_row 需要可索引首列；微信表头首列就是「交易时间」
    h = find_header_row(rows, "交易时间")
    header = [str(c).strip() if c is not None else "" for c in rows[h]]
    col = {name: idx for idx, name in enumerate(header)}

    def cell(row, name):
        idx = col.get(name)
        if idx is None or idx >= len(row) or row[idx] is None:
            return ""
        return row[idx]

    out: list[Transaction] = []
    for row in rows[h + 1:]:
        if not row or all(c is None for c in row):
            continue
        direction = str(cell(row, "收/支")).strip()
        if not is_real_transaction(direction):
            continue
        if not is_valid_status(str(cell(row, "当前状态")).strip()):  # 跳过失败/退款
            continue

        # 交易时间：datetime 直接取时间戳，字符串走 to_ms
        t = cell(row, "交易时间")
        ts_ms = int(t.timestamp() * 1000) if isinstance(t, datetime) else to_ms(str(t).strip())

        out.append(Transaction(
            交易时间=ts_ms,
            商户名称=str(cell(row, "交易对方")).strip(),
            商品描述=str(cell(row, "商品")).strip(),
            金额=parse_amount(cell(row, "金额(元)"), direction),
            收支方向=direction,
            分类=str(cell(row, "交易类型")).strip(),
            支付方式=str(cell(row, "支付方式")).strip(),
            交易状态=str(cell(row, "当前状态")).strip(),
            交易单号=str(cell(row, "交易单号")).strip(),
            数据来源="微信支付",
            账单归属方=owner,
        ))
    return out

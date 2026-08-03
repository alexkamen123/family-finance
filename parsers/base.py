"""
解析器基类与通用工具。

核心健壮性策略：**动态扫描表头行**。
实测各平台导出文件的表头行号会变（支付宝实测第25行、微信第18行，
而旧 skill 文档写的是11/17，已偏差），所以绝不写死行号——
而是扫描每一行，命中以「交易时间」开头的行即认定为表头。
"""
from __future__ import annotations

from typing import Iterator, Optional


def find_header_row(rows: list[list], key: str = "交易时间") -> int:
    """返回表头所在行索引；扫描首列是否以 key 开头。找不到抛错。"""
    for i, row in enumerate(rows):
        if row and str(row[0]).strip().startswith(key):
            return i
    raise ValueError(f"未找到以「{key}」开头的表头行，文件格式可能已变")


def is_real_transaction(direction: str) -> bool:
    """只保留真实收支，跳过「不计收支」「中性交易」等。"""
    return direction in ("支出", "收入")


# 「钱实际没花出去」的状态：订单取消/失败/已退。这些金额不应计入支出。
# 实测支付宝头部「支出合计」即扣除了「交易关闭」，与官方口径对齐。
# 注意：「等待确认收货」钱已付出，保留计入。
INVALID_STATUS = {
    "交易关闭", "交易失败", "已关闭", "已撤销", "已退款",
    "全额退款", "已全额退款", "退款成功",
}


def is_valid_status(status: str) -> bool:
    """交易状态是否代表钱真实发生。无效状态（取消/失败/退款）返回 False。"""
    return status.strip() not in INVALID_STATUS

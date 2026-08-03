"""
去重：两层策略。

第一层 — 精确去重（交易单号）
    同一笔交易在不同导出文件里单号一致，直接按单号唯一化。

第二层 — 模糊去重（时间±窗口 / 金额 / 商户）
    针对：① 云闪付图片 OCR 无单号；② 同一笔消费在微信和支付宝双渠道各记一次
    （支付宝回单第3条明确提示「快捷支付可能既产生支付宝交易也同步产生银行交易」）。
    指纹 = (金额, 商户, 分钟桶)，并对相邻分钟桶做容差比对。

用户验收点：功能搭好后，用真实重叠账单验证「相同金额、时间非常相近」的记录确实被合并。
"""
from __future__ import annotations

from collections import defaultdict
from typing import Iterable

from core.models import Transaction


def dedup(records: Iterable[Transaction], window_minutes: int = 2) -> tuple[list[Transaction], list[dict]]:
    """
    返回 (保留记录, 被去掉的重复项明细)。
    window_minutes: 模糊匹配的时间容差（分钟），默认 ±2 分钟。
    """
    kept: list[Transaction] = []
    removed: list[dict] = []

    seen_danhao: set[str] = set()
    # 模糊索引：(金额, 商户) -> 已保留记录的分钟桶列表
    fuzzy_index: dict[tuple, list[int]] = defaultdict(list)

    for r in records:
        # ── 第一层：精确单号 ──
        key = r.dedup_key()
        if key:
            if key in seen_danhao:
                removed.append({"原因": "单号重复", "单号": key, "商户": r.商户名称, "金额": r.金额})
                continue
            seen_danhao.add(key)

        # ── 第二层：模糊指纹（即便有单号也建模糊索引，用于跨渠道双记检测）──
        amt, merchant, minute = r.fuzzy_key()
        bucket = (amt, merchant)
        dup_minute = next(
            (m for m in fuzzy_index[bucket] if abs(m - minute) <= window_minutes),
            None,
        )
        if dup_minute is not None:
            removed.append({
                "原因": f"模糊重复(±{window_minutes}分钟)",
                "商户": merchant, "金额": amt,
                "时间分钟桶": minute, "撞上": dup_minute,
            })
            continue

        fuzzy_index[bucket].append(minute)
        kept.append(r)

    return kept, removed


def fingerprint_report(removed: list[dict]) -> str:
    """把去重明细整理成人话，方便用户核对是否误删。"""
    if not removed:
        return "✅ 未发现重复记录"
    lines = [f"🔍 去掉 {len(removed)} 条重复："]
    for d in removed:
        lines.append(f"  · {d['原因']} | {d.get('商户','')} | ¥{d.get('金额','')}")
    return "\n".join(lines)

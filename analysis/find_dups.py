"""
重复检测分类：区分"高置信重复"(同一笔记两次) vs "疑似真实重复消费"(两次真买)。

信号：
- 高置信重复：① 金额带精确小数(非整元)→同日同额同商户几乎不可能巧合；
             ② 一条带渠道前缀(跨行消费/网银在线/美团支付…)另一条没有→银行同笔双记。
- 低置信(保守保留)：整元金额 + 商户名完全一致 → 可能是两次真消费(两趟滴滴/两件同价货)。

只对高置信的去重；低置信列出来给人确认。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.models import connect

# 银行账单的渠道前缀，归一商户名时剥掉
PREFIXES = ["跨行消费", "跨行二维码支付", "跨行无卡消费", "网银在线", "美团支付",
            "抖音支付", "财付通", "快捷支付", "云闪付消费", "银联在线", "手机支付"]


def normalize(name: str) -> str:
    s = (name or "").strip()
    for p in PREFIXES:
        if s.startswith(p):
            s = s[len(p):].lstrip("，,、 ")
    # 剥掉"美团支付，美团黉太郎"里的二级渠道词后仍保留核心
    return s.strip()


def is_precise(amount: float) -> bool:
    """金额带非零分位 → 精确金额（如 2202.81、139.04）。"""
    cents = round(abs(amount) * 100) % 100
    return cents != 0


def find(db=None):
    conn = connect(db or str(Path(__file__).parent.parent / "data" / "finance.db"))
    rows = conn.execute("""
        SELECT id, 金额, 商户名称, 数据来源, 支付方式, 交易单号,
               strftime('%Y-%m-%d',交易时间/1000,'unixepoch','localtime') d
        FROM transactions WHERE 收支方向='支出'
    """).fetchall()

    groups = {}
    for r in rows:
        key = (r["d"], round(r["金额"], 2), normalize(r["商户名称"]))
        groups.setdefault(key, []).append(r)

    high, low = [], []
    for (d, amt, merch), recs in groups.items():
        if len(recs) < 2:
            continue
        raw_names = {r["商户名称"] for r in recs}
        prefix_variant = len(raw_names) > 1  # 同笔但一条带前缀
        if is_precise(amt) or prefix_variant:
            high.append((d, amt, merch, recs))
        else:
            low.append((d, amt, merch, recs))

    def impact(groups_list):
        return round(sum(-amt * (len(recs) - 1) for d, amt, merch, recs in groups_list), 2)

    print(f"═══ 高置信重复（建议删）：{len(high)} 组，多算 ¥{impact(high):,.2f} ═══")
    for d, amt, merch, recs in sorted(high, key=lambda x: x[1]):
        srcs = "/".join(sorted({r["数据来源"] for r in recs}))
        print(f"  {d}  ¥{-amt:>8,.2f} ×{len(recs)}  {merch[:24]:24s} [{srcs}]")

    print(f"\n═══ 低置信（整元，保守保留待确认）：{len(low)} 组，涉及 ¥{impact(low):,.2f} ═══")
    for d, amt, merch, recs in sorted(low, key=lambda x: x[1]):
        srcs = "/".join(sorted({r["数据来源"] for r in recs}))
        print(f"  {d}  ¥{-amt:>8,.2f} ×{len(recs)}  {merch[:24]:24s} [{srcs}]")

    return high, low


if __name__ == "__main__":
    find()

"""
夫妻内部转账识别（户主A ↔ 户主B）。

口径铁律：两人之间的转账（如户主A给户主B家用「粥卡门」转入）是**家内挪钱**，
净资产不变 —— 既不算家庭收入，也不算消费。否则会双计：
  - 户主B侧记成「收入」→ 虚增家庭收入（户主A工资已计）
  - 户主A侧记成「人情社交/转账」→ 被当成户主A的消费

本模块只按**对方标识（商户名/对手方）**匹配，不看商品描述，避免把
「华南师范大学医院 门诊缴费 户主B」这类真实消费误判为内部转账。

用法：
    from core.internal_transfer import find_internal, tag_internal
    rows = find_internal(conn)          # 列出命中的内部转账
    n = tag_internal(conn, commit=True) # 标 分类='内部转账'，回填子类
"""
from __future__ import annotations

# 在「对方账单」里，这些字样代表配偶本人
ZHOU_HANDLES = ("粥卡门", "户主A", "户主A")          # 户主B账单里 → 指向户主A
JING_HANDLES = ("户主B", "婧宇", "鲸鱼")            # 户主A账单里 → 指向户主B（鲸鱼🐳户主B / 婧宇）

# 仅在转账类记录上判定，避免误伤同名真实消费
TRANSFER_LIKE = ("转账", "转账红包", "微信红包", "微信红包（单发）",
                 "人情社交", "群收款", "内部转账")

INTERNAL_CAT = "内部转账"


def is_internal(owner: str, merchant: str | None, category: str | None) -> bool:
    """owner=账单归属方；merchant=对手方/商户名；category=分类。"""
    name = merchant or ""
    if category not in TRANSFER_LIKE:
        return False
    if owner == "户主B":
        return any(h in name for h in ZHOU_HANDLES)
    if owner == "户主A":
        return any(h in name for h in JING_HANDLES)
    return False


def find_internal(conn) -> list:
    rows = conn.execute(
        "SELECT id,账单归属方,商户名称,商品描述,金额,分类,子类,收支方向,bitable_id,交易时间 "
        "FROM transactions").fetchall()
    return [r for r in rows if is_internal(r["账单归属方"], r["商户名称"], r["分类"])]


def tag_internal(conn, commit: bool = False) -> list:
    """把命中的内部转账标记为 分类='内部转账'，子类按方向写 配偶转入/配偶转出。返回命中明细。"""
    hits = find_internal(conn)
    for r in hits:
        sub = "配偶转入" if r["收支方向"] == "收入" else "配偶转出"
        conn.execute("UPDATE transactions SET 分类=?, 子类=? WHERE id=?",
                     (INTERNAL_CAT, sub, r["id"]))
    if commit:
        conn.commit()
    return hits


if __name__ == "__main__":
    import sqlite3
    from pathlib import Path
    db = str(Path(__file__).parent.parent / "data" / "finance.db")
    c = sqlite3.connect(db)
    c.row_factory = sqlite3.Row
    hits = find_internal(c)
    print(f"命中内部转账 {len(hits)} 笔：")
    tot_in = tot_out = 0.0
    for r in hits:
        d = r["收支方向"]
        amt = abs(r["金额"])
        tot_in += amt if d == "收入" else 0
        tot_out += amt if d == "支出" else 0
        print(f"  #{r['id']} [{r['账单归属方']}] {d} ¥{amt:,.0f}  {r['商户名称']}  现分类={r['分类']}")
    print(f"\n  户主A转出户主B ¥{tot_out:,.0f} ｜户主B侧记入 ¥{tot_in:,.0f}（差额={'户主B银行卡未导入' if tot_out>tot_in else ''}）")

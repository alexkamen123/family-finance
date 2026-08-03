"""
速记吸收：月度账单导入后，用带单号的正式记录替换截图速记，保证不双计。

匹配规则（PRD §4）：金额精确相等 + 交易时间差 ≤48h 的正式记录（有单号、非速记）。
命中后（PRD 决策④打标保留）：
  - Bitable 侧：速记记录 交易状态='已吸收'、商品描述追加吸收标注 —— 主库留审计；
  - 本地镜像：删除速记行（lark_sync.pull 也会跳过 已吸收，两侧口径一致）；
  - quick_captures 台账：status='已吸收'。
状态必须落在 Bitable：本地镜像是 pull(replace=True) 全量重建的，本地打标会丢。

用法：python core/quick_absorb.py [--dry-run]   （import_bills.py 导入后也会自动调）
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.llm_router import cfg
from core.models import connect

WINDOW_MS = 48 * 3600 * 1000  # 速记时间=支付当下，账单时间=平台记录，容差 48h 足够
# 先用后付：下单时速记，扣款要等确认收货（可迟十几天），账单里的正式记录晚很多才出现
BNPL_WINDOW_MS = 30 * 24 * 3600 * 1000


def absorb(db_path: str | None = None, dry_run: bool = False) -> dict:
    conn = connect(db_path or cfg()["paths"]["db"])
    notes = conn.execute(
        "SELECT * FROM transactions WHERE 数据来源='截图速记'").fetchall()
    absorbed, ambiguous = [], []

    for n in notes:
        win = BNPL_WINDOW_MS if "先用后付" in (n["商品描述"] or "") else WINDOW_MS
        cands = conn.execute(
            "SELECT id,交易单号,商户名称,交易时间 FROM transactions "
            "WHERE 交易单号!='' AND 数据来源!='截图速记' AND round(金额,2)=round(?,2) "
            "AND abs(交易时间-?)<=? ORDER BY abs(交易时间-?)",
            (n["金额"], n["交易时间"], win, n["交易时间"])).fetchall()
        if not cands:
            continue
        if len(cands) > 1 and not any(_similar(n["商户名称"], c["商户名称"]) for c in cands):
            ambiguous.append({"速记": n["商户名称"], "金额": n["金额"],
                              "候选": [c["商户名称"] for c in cands[:3]]})
            continue
        # 多候选时优先商户相近的，否则取时间最近的第一条
        hit = next((c for c in cands if _similar(n["商户名称"], c["商户名称"])), cands[0])
        absorbed.append((n, hit))

    if dry_run or not absorbed:
        return {"absorbed": len(absorbed), "ambiguous": ambiguous, "dry_run": dry_run}

    from core import lark_sync
    updates = [{"record_id": n["bitable_id"],
                "fields": {"交易状态": "已吸收",
                           "商品描述": f"{n['商品描述'] or ''}｜已被账单{hit['交易单号'][:24]}吸收"}}
               for n, hit in absorbed if n["bitable_id"]]
    lark_sync.batch_update_fields(updates)

    for n, hit in absorbed:
        conn.execute("DELETE FROM transactions WHERE id=?", (n["id"],))
        if n["bitable_id"]:
            conn.execute("UPDATE quick_captures SET status='已吸收', "
                         "detail=detail||'｜吸收方单号:'||? WHERE bitable_id=?",
                         (hit["交易单号"], n["bitable_id"]))
    conn.commit()
    return {"absorbed": len(absorbed), "ambiguous": ambiguous, "pushed": len(updates)}


def _similar(a: str, b: str) -> bool:
    """商户名相近：截图名(如'山姆会员商店')常与账单主体名(如'沃尔玛…公司')不同，
    只做弱校验——任一方包含另一方的前4个字符即算相近。"""
    a, b = (a or "").strip(), (b or "").strip()
    return bool(a and b and (a[:4] in b or b[:4] in a))


if __name__ == "__main__":
    dry = "--dry-run" in sys.argv
    r = absorb(dry_run=dry)
    tag = "[dry-run] " if dry else "✅ "
    print(f"{tag}吸收速记 {r['absorbed']} 笔" +
          (f"，{len(r['ambiguous'])} 笔多候选待人工: {r['ambiguous']}" if r["ambiguous"] else ""))

"""
应用月度精细分类结果到本地库 + 飞书主库。

顺序铁律：
  1. 先打**内部转账**标记（最高优先级，覆盖分类器；夫妻家内挪钱）
  2. 再应用分类器结果（大类→分类，子类→子类），跳过已标内部转账的 id
  3. 把所有受影响记录按 bitable_id 推回飞书（batch_update，自动链接/新增选项）

用法：
    python core/apply_classification.py /tmp/ajing_classified.json
    （JSON 为 [{"id","大类","子类","confidence"}, ...]，classify_month workflow 的 items）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
from core.models import connect
from core import lark_sync as L
from core.internal_transfer import tag_internal
from core.evolution_log import log_evolution, default_log_path, PROJECT

CLASSIFY_VERSION = "taxonomy-v1"  # 分类体系版本：13大类+子类，sonnet批量


def apply(class_file: str, push: bool = True) -> dict:
    cfg = L._cfg()
    conn = connect(str(ROOT / cfg["paths"]["db"]))

    # 1. 内部转账（优先，覆盖分类器）
    hits = tag_internal(conn, commit=False)
    internal_ids = {str(r["id"]) for r in hits}

    # 2. 分类器结果
    items = json.load(open(class_file))
    applied, skipped = 0, 0
    for it in items:
        if str(it["id"]) in internal_ids:
            skipped += 1
            continue
        conn.execute("UPDATE transactions SET 分类=?, 子类=? WHERE id=?",
                     (it["大类"], it.get("子类", ""), it["id"]))
        applied += 1
    conn.commit()

    # 3. 推飞书：所有受影响记录（内部转账 + 分类器命中）
    affected = internal_ids | {str(it["id"]) for it in items}
    qmarks = ",".join("?" * len(affected))
    rows = conn.execute(
        f"SELECT id,bitable_id,分类,子类 FROM transactions WHERE id IN ({qmarks})",
        tuple(affected)).fetchall()
    updates = [{"record_id": r["bitable_id"],
                "fields": {"分类": r["分类"] or "", "子类": r["子类"] or ""}}
               for r in rows if r["bitable_id"]]
    no_bid = [r["id"] for r in rows if not r["bitable_id"]]

    pushed = 0
    if push and updates:
        pushed = L.batch_update_fields(updates)

    # 自进化留痕：分类命中率(high置信占比)、应用条数、内部转账剔除数
    try:
        total = len(items)
        high = sum(1 for it in items if str(it.get("confidence", "")).lower() == "high")
        hit_rate = round(high / total, 4) if total else 0
        stem = Path(class_file).stem
        rid = f"classify-{stem}"
        log_evolution(default_log_path(), PROJECT, "cls_hit_rate", hit_rate,
                      param_version=CLASSIFY_VERSION, run_id=rid,
                      note=f"high={high}/{total}")
        log_evolution(default_log_path(), PROJECT, "cls_applied", applied,
                      param_version=CLASSIFY_VERSION, run_id=rid, note=stem)
        log_evolution(default_log_path(), PROJECT, "cls_internal_tagged",
                      len(internal_ids), param_version=CLASSIFY_VERSION, run_id=rid,
                      note=stem)
    except Exception as e:  # 留痕失败绝不影响分类落库
        print(f"(evolution_log skip: {e})")

    return {"internal": len(internal_ids), "applied": applied, "skipped_internal": skipped,
            "affected": len(affected), "pushed": pushed, "no_bitable_id": no_bid}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: python core/apply_classification.py <classified.json> [--no-push]"); sys.exit(1)
    res = apply(sys.argv[1], push="--no-push" not in sys.argv)
    print(json.dumps(res, ensure_ascii=False, indent=2))

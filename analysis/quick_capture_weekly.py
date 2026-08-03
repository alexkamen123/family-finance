"""
速记周报：汇总最近7天的敲背截图速记，发账单群一条（PRD 决策①：单笔不进群防刷屏）。

launchd 每周日 21:00 触发（config/ai.quick-capture-weekly.plist）。
本周零速记则不发（没有噪音）。手动跑：python analysis/quick_capture_weekly.py [--dry-run]
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.llm_router import cfg
from core.models import connect


def build_report(db_path: str | None = None) -> str | None:
    conn = connect(db_path or cfg()["paths"]["db"])
    caps = conn.execute(
        "SELECT status, amount, merchant FROM quick_captures "
        "WHERE captured_at >= datetime('now','localtime','-7 days')").fetchall()
    if not caps:
        return None

    ok = [c for c in caps if c["status"] in ("已入库", "已吸收")]
    absorbed = sum(1 for c in caps if c["status"] == "已吸收")
    failed = sum(1 for c in caps if c["status"] == "识别失败")
    total = sum(abs(c["amount"] or 0) for c in ok)
    cats = Counter()
    for r in conn.execute(
            "SELECT 分类, -金额 amt FROM transactions WHERE 数据来源='截图速记' "
            "AND 收支方向='支出' AND 交易时间 >= (strftime('%s','now','-7 days'))*1000"):
        cats[r["分类"] or "其他"] += r["amt"]

    lines = [f"📸 本周速记周报：记 {len(ok)} 笔 · 合计 ¥{total:,.2f}"]
    if cats:
        lines.append("分布：" + "，".join(f"{k} ¥{v:,.0f}" for k, v in cats.most_common(5)))
    if absorbed:
        lines.append(f"其中 {absorbed} 笔已被正式账单吸收（不双计）")
    if failed:
        lines.append(f"⚠️ {failed} 笔识别失败，图在 data/quick_captures/ 待人工处理")
    return "\n".join(lines)


if __name__ == "__main__":
    text = build_report()
    if not text:
        print("本周无速记，不发。")
        sys.exit(0)
    print(text)
    if "--dry-run" not in sys.argv:
        from core.send_feishu_file import _token, send_msg, _default_chat
        send_msg(_token(), _default_chat(), "text", {"text": text})
        print("✓ 已发账单群")

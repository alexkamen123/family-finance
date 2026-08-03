"""
大额事件录入：账单里没有的大额（月子/月嫂/大额转账，常由户主B经手）。

这些是净资产对账的关键缺口——金额大、不走微信/支付宝、户主B经手。
对账把它们纳入，差额才能收敛。小额日常不必录，由对账残差吸收。

用法：
    python core/update_event.py --date 2026-05-28 --amount 25000 --category 月子 --payer 户主B --estimate --notes "月子中心尾款"
    python core/update_event.py --list
    python core/update_event.py --del 3        # 删除某条
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.models import connect


def _db():
    cfg = yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))
    return connect(cfg["paths"]["db"])


def add(date, amount, direction, payer, category, notes, estimate):
    conn = _db()
    conn.execute("""INSERT INTO large_events (date, amount_cny, direction, payer, category, notes, is_estimate)
                    VALUES (?,?,?,?,?,?,?)""",
                 (date, amount, direction, payer, category, notes, 1 if estimate else 0))
    conn.commit()


def show():
    conn = _db()
    print("═══ 大额事件台账 ═══")
    rows = list(conn.execute("SELECT * FROM large_events ORDER BY date"))
    if not rows:
        print("  (空)")
        return
    for r in rows:
        est = " [粗估]" if r["is_estimate"] else ""
        print(f"  #{r['id']} {r['date']}  {r['direction']} ¥{r['amount_cny']:>9,.0f}  {r['category'] or '':6s} {r['payer'] or '':6s} {r['notes'] or ''}{est}")
    out = sum(r["amount_cny"] for r in rows if r["direction"] == "支出")
    print(f"  ── 支出合计 ¥{out:,.0f} ──")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date")
    ap.add_argument("--amount", type=float)
    ap.add_argument("--direction", default="支出")
    ap.add_argument("--payer")
    ap.add_argument("--category")
    ap.add_argument("--notes")
    ap.add_argument("--estimate", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--del", dest="delete", type=int)
    args = ap.parse_args()

    if args.delete:
        conn = _db()
        conn.execute("DELETE FROM large_events WHERE id=?", (args.delete,))
        conn.commit()
        print(f"已删除 #{args.delete}")
    elif args.list or not (args.date and args.amount):
        show()
        return
    else:
        add(args.date, args.amount, args.direction, args.payer, args.category, args.notes, args.estimate)
        print(f"✅ 录入 {args.date} {args.category} ¥{args.amount:,.0f}")
    show()


if __name__ == "__main__":
    main()

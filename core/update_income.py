"""
收入录入：工资走银行代发，不在账单流水里，单独按月按人记实发。

按 (月份, 人) 幂等：同月同人重复录入是更新。对账用它补上流水缺的工资。

用法：
    python core/update_income.py --month 2026-05 --person 户主A --net 20000.00 --gross 28000.00
    python core/update_income.py --list                       # 查看已录收入
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.models import connect

import yaml


def _db():
    cfg = yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))
    return connect(cfg["paths"]["db"])


def upsert(month, person, net, gross=None, notes=None):
    conn = _db()
    exists = conn.execute("SELECT id FROM income WHERE month=? AND person=?", (month, person)).fetchone()
    if exists:
        conn.execute("UPDATE income SET net_cny=?, gross_cny=?, notes=? WHERE month=? AND person=?",
                     (net, gross, notes, month, person))
        mode = "更新"
    else:
        conn.execute("INSERT INTO income (month, person, net_cny, gross_cny, notes) VALUES (?,?,?,?,?)",
                     (month, person, net, gross, notes))
        mode = "新增"
    conn.commit()
    return mode


def show():
    conn = _db()
    print("═══ 收入台账 ═══")
    rows = list(conn.execute("SELECT month, person, net_cny, gross_cny FROM income ORDER BY month, person"))
    if not rows:
        print("  (空)")
        return
    by_month = {}
    for r in rows:
        print(f"  {r['month']}  {r['person']:6s}  实发 ¥{r['net_cny']:>10,.2f}" +
              (f"  (应发 {r['gross_cny']:,.0f})" if r['gross_cny'] else ""))
        by_month[r['month']] = by_month.get(r['month'], 0) + r['net_cny']
    print("  ── 家庭月合计 ──")
    for m, total in by_month.items():
        print(f"  {m}  家庭实发合计 ¥{total:,.2f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--month", help="YYYY-MM")
    ap.add_argument("--person")
    ap.add_argument("--net", type=float, help="银行实发(到手)")
    ap.add_argument("--gross", type=float, help="应发")
    ap.add_argument("--notes")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()

    if args.list or not (args.month and args.person and args.net is not None):
        show()
        return
    mode = upsert(args.month, args.person, args.net, args.gross, args.notes)
    print(f"✅ {mode} {args.month} {args.person} 实发 ¥{args.net:,.2f}")
    show()


if __name__ == "__main__":
    main()

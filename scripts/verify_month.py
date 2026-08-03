#!/usr/bin/env python3
"""月度数据核实（标准脚本，替代即兴 inline 查询）。

用法：python scripts/verify_month.py 2026-06

背景：中文列名 + 毫秒时间戳的库，即兴拼 SQL 极易用错列名/单位而不报错、
只返回错误结果（曾把 6 月 307 条误判成 27 条）。任何「某月没导入/数据缺了」
的结论，先跑本脚本核实，再采信。
"""
import datetime
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent


def ms(y, m, d):
    return int(datetime.datetime(y, m, d).timestamp() * 1000)


def main():
    if len(sys.argv) < 2 or len(sys.argv[1]) != 7:
        print(__doc__)
        sys.exit(1)
    ym = sys.argv[1]
    y, m = int(ym[:4]), int(ym[5:7])
    lo = ms(y, m, 1)
    hi = ms(y + (m == 12), m % 12 + 1, 1)

    c = sqlite3.connect(ROOT / "data" / "finance.db")
    total = c.execute("select count(*) from transactions").fetchone()[0]
    print(f"transactions 总行数: {total}\n")
    print("按月分布(近8个月):")
    for mm, n in c.execute(
            "select strftime('%Y-%m', 交易时间/1000, 'unixepoch', 'localtime') mm, count(*) "
            "from transactions group by mm order by mm desc limit 8"):
        print(f"  {mm}: {n}" + ("  <== 目标月" if mm == ym else ""))

    q = "from transactions where 交易时间>=? and 交易时间<?"
    n = c.execute(f"select count(*) {q}", (lo, hi)).fetchone()[0]
    print(f"\n{ym} 总条数: {n}")
    for label, col in [("按归属方", "账单归属方"), ("按来源", "数据来源")]:
        rows = c.execute(f"select {col}, count(*) {q} group by {col}", (lo, hi)).fetchall()
        print(f"  {label}: {rows}")
    rows = c.execute(f"select substr(created_at,1,10), count(*) {q} group by 1", (lo, hi)).fetchall()
    print(f"  按入库日: {rows}")
    exp = c.execute(f"select sum(-金额) {q} and 收支方向='支出'", (lo, hi)).fetchone()[0] or 0
    inc = c.execute(f"select sum(金额) {q} and 收支方向='收入'", (lo, hi)).fetchone()[0] or 0
    print(f"  支出合计: ¥{exp:,.2f} | 收入合计: ¥{inc:,.2f}")
    c.close()


if __name__ == "__main__":
    main()

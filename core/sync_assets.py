"""
资产快照同步：把旧 family_assets.db 的 snapshots 接管进 finance.db。

幂等：按 date 去重，重复运行不会插入重复快照。
旧库结构与新库 snapshots 表完全一致，逐行搬运即可。
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.models import connect

SNAPSHOT_COLS = [
    "date", "total_assets_cny", "total_debt_cny", "stock_risk_cny",
    "stable_invest_cny", "domestic_cash_cny", "hk_locked_cny", "hk_ammo_cny",
    "monthly_income_cny", "monthly_expense_cny", "notes",
]


def upsert_snapshot(conn: sqlite3.Connection, row: dict) -> bool:
    """按 date 幂等插入。返回 True=新增，False=已存在跳过。"""
    exists = conn.execute("SELECT 1 FROM snapshots WHERE date=?", (row["date"],)).fetchone()
    if exists:
        return False
    cols = [c for c in SNAPSHOT_COLS if c in row]
    placeholders = ",".join("?" * len(cols))
    conn.execute(
        f"INSERT INTO snapshots ({','.join(cols)}) VALUES ({placeholders})",
        [row[c] for c in cols],
    )
    conn.commit()
    return True


def migrate_legacy(legacy_db: str, finance_db: str) -> int:
    """从旧 family_assets.db 搬运所有快照。返回新增条数。"""
    src = sqlite3.connect(legacy_db)
    src.row_factory = sqlite3.Row
    dst = connect(finance_db)
    n = 0
    for r in src.execute("SELECT * FROM snapshots ORDER BY date"):
        row = {c: r[c] for c in SNAPSHOT_COLS if c in r.keys()}
        if upsert_snapshot(dst, row):
            n += 1
            print(f"  + 迁入快照 {row['date']}  总资产¥{row['total_assets_cny']:,.0f}")
    src.close()
    return n


# V1.1 资产优化配置方案（2026-05-20）的快照，补成第二个数据点
# 口径说明：活期/灵活理财/定期/投资为方案分类，与旧库境内/境外口径略异，notes 注明。
V11_SNAPSHOT = {
    "date": "2026-05-20",
    "total_assets_cny": 600000.47,
    "total_debt_cny": 20000.00,            # 账户A 14000 + 账户B 6000
    "stock_risk_cny": 40000.00,            # 投资
    "stable_invest_cny": 300000.00,        # 灵活理财 290000 + 定期 10000
    "domestic_cash_cny": 260000.00,        # 活期（含港币活期，口径与上条略异）
    "monthly_income_cny": 29000,
    "monthly_expense_cny": 11000,          # V1.1 现金流建模的日常消费基准
    "notes": "来源:资产优化配置方案V1.1。口径=方案分类(活期/灵活理财/定期/投资)。净资产≈580,000。汇丰50万门槛容错30,000。",
}


if __name__ == "__main__":
    import yaml
    cfg = yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))
    legacy = cfg["paths"]["legacy_assets_db"]
    finance = cfg["paths"]["db"]
    Path(finance).parent.mkdir(parents=True, exist_ok=True)

    print(f"═══ 接管旧资产库 → {finance} ═══")
    n = migrate_legacy(legacy, finance)
    print(f"\n═══ 补 V1.1 方案快照(2026-05-20) ═══")
    added = upsert_snapshot(connect(finance), V11_SNAPSHOT)
    print(f"  {'+ 已补入' if added else '· 已存在'}  2026-05-20  总资产¥600,000")

    # 打印资产线现状
    conn = connect(finance)
    print(f"\n═══ 资产线快照（{conn.execute('SELECT COUNT(*) FROM snapshots').fetchone()[0]} 个点）═══")
    for r in conn.execute("SELECT date,total_assets_cny,total_debt_cny,monthly_income_cny,monthly_expense_cny FROM snapshots ORDER BY date"):
        net = r["total_assets_cny"] - r["total_debt_cny"]
        print(f"  {r['date']}  总资产¥{r['total_assets_cny']:>10,.0f}  净资产¥{net:>10,.0f}  月收支{r['monthly_income_cny']:.0f}/{r['monthly_expense_cny']:.0f}")

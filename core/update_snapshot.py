"""
资产快照录入：每月盘点时一条命令更新资产线。

设计：未提供的字段从最近一条快照「继承」（资产结构月度变化不大，只填变化项即可）。
按 date 幂等：同日重复录入是更新而非新增。录完打印与上次的净资产变化。

用法示例：
    # 6月盘点，只更新总资产/负债/月支出，其余沿用上次
    python core/update_snapshot.py --date 2026-06-13 --total 600000 --debt 12000 \
        --income 29000 --expense 13000 --notes "6月盘点：月嫂费已结清"

    # 看看会写什么但不落库
    python core/update_snapshot.py --total 600000 --dry-run
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.models import connect
from core.evolution_log import log_evolution, default_log_path, PROJECT

SNAPSHOT_VERSION = "snapshot-v1"  # 快照口径：缺字段继承上次、按 date 幂等

# 命令行参数 → snapshots 列
FIELD_MAP = {
    "total": "total_assets_cny",
    "debt": "total_debt_cny",
    "stock": "stock_risk_cny",
    "stable": "stable_invest_cny",
    "cash": "domestic_cash_cny",
    "hk_locked": "hk_locked_cny",
    "hk_ammo": "hk_ammo_cny",
    "income": "monthly_income_cny",
    "expense": "monthly_expense_cny",
}
ALL_COLS = list(FIELD_MAP.values()) + ["notes"]


def latest_snapshot(conn):
    return conn.execute("SELECT * FROM snapshots ORDER BY date DESC LIMIT 1").fetchone()


def update(args) -> dict:
    import yaml
    cfg = yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))
    conn = connect(cfg["paths"]["db"])

    prev = latest_snapshot(conn)
    base = {c: (prev[c] if prev and c in prev.keys() else None) for c in ALL_COLS}

    # 用提供的参数覆盖
    inherited, updated = [], []
    for argname, col in FIELD_MAP.items():
        val = getattr(args, argname)
        if val is not None:
            base[col] = val
            updated.append(col)
        elif base[col] is not None:
            inherited.append(col)
    if args.notes is not None:
        base["notes"] = args.notes
    base["date"] = args.date

    if args.dry_run:
        return {"row": base, "updated": updated, "inherited": inherited, "wrote": False}

    exists = conn.execute("SELECT id FROM snapshots WHERE date=?", (args.date,)).fetchone()
    cols = [c for c in ["date"] + ALL_COLS if base.get(c) is not None]
    if exists:
        sets = ",".join(f"{c}=?" for c in cols if c != "date")
        conn.execute(f"UPDATE snapshots SET {sets} WHERE date=?",
                     [base[c] for c in cols if c != "date"] + [args.date])
    else:
        conn.execute(f"INSERT INTO snapshots ({','.join(cols)}) VALUES ({','.join('?'*len(cols))})",
                     [base[c] for c in cols])
    conn.commit()
    return {"row": base, "updated": updated, "inherited": inherited,
            "wrote": True, "mode": "更新" if exists else "新增"}


def main():
    ap = argparse.ArgumentParser(description="录入家庭资产快照")
    ap.add_argument("--date", default=date.today().isoformat(), help="盘点日期 YYYY-MM-DD，默认今天")
    ap.add_argument("--total", type=float, help="总资产")
    ap.add_argument("--debt", type=float, help="总负债")
    ap.add_argument("--stock", type=float, help="风险投资(股票)")
    ap.add_argument("--stable", type=float, help="稳健理财")
    ap.add_argument("--cash", type=float, help="境内灵活活期")
    ap.add_argument("--hk-locked", type=float, dest="hk_locked", help="境外不能动")
    ap.add_argument("--hk-ammo", type=float, dest="hk_ammo", help="境外弹药")
    ap.add_argument("--income", type=float, help="月收入")
    ap.add_argument("--expense", type=float, help="月支出")
    ap.add_argument("--notes", help="备注")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    res = update(args)
    r = res["row"]
    net = (r.get("total_assets_cny") or 0) - (r.get("total_debt_cny") or 0)
    tag = "[dry-run] " if not res["wrote"] else f"✅ {res['mode']} "
    print(f"{tag}{r['date']} 快照")
    print(f"   总资产 ¥{r.get('total_assets_cny') or 0:,.0f}  负债 ¥{r.get('total_debt_cny') or 0:,.0f}  净资产 ¥{net:,.0f}")
    print(f"   月收支 {r.get('monthly_income_cny') or 0:.0f}/{r.get('monthly_expense_cny') or 0:.0f}")
    if res["updated"]:
        print(f"   本次更新: {', '.join(res['updated'])}")
    if res["inherited"]:
        print(f"   沿用上次: {', '.join(res['inherited'])}")
    if res["wrote"]:
        print("   ➜ 记得刷新仪表盘: python web/export_data.py")
        # 自进化留痕：每次落库快照记一次净资产/总资产/负债，构成资产线时间序列
        try:
            rid = f"snapshot-{r['date']}"
            log_evolution(default_log_path(), PROJECT, "net_worth", round(net, 2),
                          param_version=SNAPSHOT_VERSION, run_id=rid, note=r["date"])
            log_evolution(default_log_path(), PROJECT, "total_assets",
                          round(r.get("total_assets_cny") or 0, 2),
                          param_version=SNAPSHOT_VERSION, run_id=rid, note=r["date"])
            log_evolution(default_log_path(), PROJECT, "total_debt",
                          round(r.get("total_debt_cny") or 0, 2),
                          param_version=SNAPSHOT_VERSION, run_id=rid, note=r["date"])
        except Exception as e:  # 留痕失败绝不影响快照录入
            print(f"   (evolution_log skip: {e})")


if __name__ == "__main__":
    main()

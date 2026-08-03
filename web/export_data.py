"""
把 finance.db 导出成 PWA 仪表盘吃的 data.json。

三栏数据：
  花了多少 —— 本月支出总额 + 分类汇总 + 月度趋势
  存下多少 —— 资产净值趋势 + 存钱目标进度（按当前月结余年化预估）
  该怎么调 —— 告警引擎输出
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.models import connect
from analysis.alert_engine import run as run_alerts
from analysis.goal_100w import trajectory, on_track, scenarios, PLAN


def export(db_path: str | None = None, out: str | None = None) -> dict:
    cfg = yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))
    db = db_path or cfg["paths"]["db"]
    out = out or str(Path(__file__).parent / "data.json")
    conn = connect(db)

    # ── 花了多少 ──
    # 月度汇总（支出取正展示）
    by_month = [dict(r) for r in conn.execute("""
        SELECT strftime('%Y-%m', 交易时间/1000, 'unixepoch', 'localtime') AS month,
               ROUND(SUM(CASE WHEN 收支方向='支出' THEN -金额 ELSE 0 END),2) AS expense,
               ROUND(SUM(CASE WHEN 收支方向='收入' THEN 金额 ELSE 0 END),2) AS income
        FROM transactions GROUP BY month ORDER BY month
    """)]
    latest_month = by_month[-1]["month"] if by_month else None

    # 本月分类汇总（支出）
    by_category = [dict(r) for r in conn.execute("""
        SELECT CASE WHEN 分类 IS NULL OR 分类='' THEN '未分类' ELSE 分类 END AS name,
               ROUND(SUM(-金额),2) AS amount, COUNT(*) AS cnt
        FROM transactions
        WHERE 收支方向='支出'
          AND strftime('%Y-%m', 交易时间/1000, 'unixepoch', 'localtime')=?
        GROUP BY name ORDER BY amount DESC
    """, (latest_month,))] if latest_month else []

    month_total = round(sum(c["amount"] for c in by_category), 2)

    # Top 单笔支出（本月）
    top_spend = [dict(r) for r in conn.execute("""
        SELECT 商户名称 AS merchant, -金额 AS amount, 分类 AS category,
               strftime('%m-%d', 交易时间/1000, 'unixepoch', 'localtime') AS day
        FROM transactions
        WHERE 收支方向='支出'
          AND strftime('%Y-%m', 交易时间/1000, 'unixepoch', 'localtime')=?
        ORDER BY 金额 ASC LIMIT 8
    """, (latest_month,))] if latest_month else []

    # ── 存下多少 ──
    snaps = [dict(r) for r in conn.execute("""
        SELECT date, total_assets_cny, total_debt_cny,
               monthly_income_cny, monthly_expense_cny
        FROM snapshots ORDER BY date
    """)]
    for s in snaps:
        s["net"] = round((s["total_assets_cny"] or 0) - (s["total_debt_cny"] or 0), 2)

    goal = cfg["family"]["savings_goal_cny"]
    latest_snap = snaps[-1] if snaps else None
    # ── 北极星：净资产环比（最近两个实拍点；剔除一次性大额看真实储蓄）──
    networth_change = None
    if len(snaps) >= 2:
        prev, last = snaps[-2], snaps[-1]
        d0 = datetime.strptime(prev["date"], "%Y-%m-%d")
        d1 = datetime.strptime(last["date"], "%Y-%m-%d")
        days = max(1, (d1 - d0).days)
        change = round(last["net"] - prev["net"], 2)
        one_time = conn.execute(
            "SELECT COALESCE(SUM(amount_cny),0) s FROM large_events WHERE direction='支出' AND date>=? AND date<=?",
            (prev["date"], last["date"])).fetchone()["s"]
        underlying = round(change + one_time, 2)
        networth_change = {
            "from": prev["date"], "to": last["date"], "days": days,
            "change": change, "monthly": round(change / days * 30.44, 2),
            "one_time": round(one_time, 2), "underlying_change": underlying,
            "underlying_monthly": round(underlying / days * 30.44, 2),
        }

    # ── 2年存够100w：月度目标线 + 实际对比 ──
    target_line = trajectory()                 # 兼容：达标线（base 场景）
    scenario_lines = scenarios()               # 年终奖三档：达标7万/悲观5万/悲观零
    plan_status = on_track(latest_snap["net"], latest_snap["date"][:7]) if latest_snap else None
    goal_plan = {
        "target": PLAN["target"], "deadline": PLAN["deadline"],
        "start_net": PLAN["start_net"], "monthly_save": PLAN["monthly_save"],
        "annual_bonus": PLAN["annual_bonus"], "status": plan_status,
    }

    # ── 该怎么调 ──
    alerts = run_alerts(db)

    data = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "spend": {
            "month": latest_month,
            "total": month_total,
            "by_category": by_category,
            "by_month": by_month,
            "top": top_spend,
        },
        "savings": {
            "goal": goal,
            "latest_net": latest_snap["net"] if latest_snap else None,
            "networth_change": networth_change,
            "snapshots": snaps,
            "goal_plan": goal_plan,
            "target_line": target_line,
            "scenarios": scenario_lines,
        },
        "alerts": alerts,
    }

    Path(out).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


if __name__ == "__main__":
    d = export()
    nc = d["savings"]["networth_change"]
    print(f"✅ data.json 已导出")
    print(f"   本月({d['spend']['month']}) 支出 ¥{d['spend']['total']:,.0f}，{len(d['spend']['by_category'])} 个分类")
    print(f"   资产快照 {len(d['savings']['snapshots'])} 点，净资产 ¥{d['savings']['latest_net']:,.0f}")
    if nc:
        print(f"   净资产环比({nc['from']}→{nc['to']}): {nc['change']:+,.0f}  剔一次性{nc['one_time']:,.0f}后: {nc['underlying_change']:+,.0f}")
    print(f"   告警 {len(d['alerts'])} 条")
    gp = d["savings"]["goal_plan"]
    if gp and gp["status"]:
        st = gp["status"]
        print(f"   2年100w进度 {st['progress_pct']}%｜目标线¥{st['target_net']:,.0f} 实际¥{st['actual_net']:,.0f} → {'领先' if st['ahead'] else '落后'}¥{abs(st['diff']):,.0f}")
    for sc in d["savings"].get("scenarios", []):
        mark = "✅" if sc["hit"] else f"缺¥{sc['gap']:,.0f}"
        print(f"   {sc['label']}: 2年后 ¥{sc['end_net']:,.0f} {mark}")

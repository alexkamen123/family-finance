"""
告警引擎：把资产优化配置方案 V1.1 的硬规则代码化。

把原本锁在静态 PDF 里、需要人工重跑 5 个 AI 角色才更新的判断，
变成读 finance.db + config 规则参数、每次自动重算的告警。

四条规则：
  R1 汇丰50万门槛监控   —— 卓越理财权益不能丢
  R2 现金流前瞻预警     —— 哪个月会负结余
  R3 定投时点提醒       —— 本月 VOO/QQQM 该投了吗
  R4 闲置资金探测       —— 多少活期在"睡觉"可激活

输出写入 alerts 表，并返回结构化列表供 PWA 仪表盘"该怎么调"栏使用。
"""
from __future__ import annotations

import sqlite3
import sys
from datetime import date
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.models import connect

LEVELS = {"danger": "🔴", "warn": "🟡", "info": "🟢"}


def _cfg() -> dict:
    return yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))


def _latest_snapshot(conn: sqlite3.Connection):
    return conn.execute("SELECT * FROM snapshots ORDER BY date DESC LIMIT 1").fetchone()


# ── R1 汇丰50万门槛 ──────────────────────────────────────────────────
def rule_hsbc_threshold(cfg, snap) -> list[dict]:
    r = cfg["rules"]
    total = r["hsbc_china_total_cny"]
    floor = r["hsbc_threshold_cny"]
    buffer = total - floor
    if total < floor:
        lvl, msg = "danger", f"汇丰中国总资产 ¥{total:,.0f} 已跌破50万门槛 ¥{floor:,.0f}，卓越理财权益面临丧失！缺口 ¥{floor-total:,.0f}"
    elif total < r["hsbc_warn_cny"]:
        tgt = r.get("hsbc_buffer_target_cny", 40000)
        need = max(0, tgt - buffer)
        lvl, msg = "warn", f"汇丰中国 ¥{total:,.0f} 逼近50万门槛，缓冲仅 ¥{buffer:,.0f}(薄如纸)。大额一律走非汇丰；用工资结余把缓冲垫到 ¥{tgt:,.0f}（还需 ¥{need:,.0f}）"
    else:
        lvl, msg = "info", f"汇丰中国总资产 ¥{total:,.0f}，安全高于门槛 ¥{buffer:,.0f}"
    return [{"rule": "hsbc_threshold", "level": lvl, "message": msg}]


# ── R2 信用卡未还(还卡，走非汇丰) ────────────────────────────────────
def rule_credit_card(cfg, snap) -> list[dict]:
    if snap is None:
        return []
    debt = snap["total_debt_cny"] or 0
    if debt > 0:
        return [{"rule": "credit_card", "level": "danger",
                 "message": f"信用卡待还 ¥{debt:,.0f} → 尽快还清，务必走非汇丰账户(招行/农行/A股回笼)，避免误从汇丰出冲击50万门槛"}]
    return []


# ── R5 权益配置偏离(靠定投爬升，勿梭哈) ──────────────────────────────
def rule_equity_allocation(cfg, snap) -> list[dict]:
    if snap is None:
        return []
    total = snap["total_assets_cny"] or 0
    equity = snap["stock_risk_cny"] or 0
    if total <= 0:
        return []
    pct = equity / total * 100
    target = cfg["rules"].get("equity_target_pct", 15)
    if pct < target - 1:
        gap = round(total * target / 100 - equity)
        return [{"rule": "equity_alloc", "level": "warn",
                 "message": f"权益仅 {pct:.0f}%(¥{equity:,.0f})低于目标 {target}%，缺口 ¥{gap:,.0f}。维持卡门智投每月定投爬升(~1年达标)，绝不一次性梭哈；只增VOO/QQQM宽基、停加仓NVDA/美光"}]
    return [{"rule": "equity_alloc", "level": "info",
             "message": f"权益 {pct:.0f}%，已达目标 {target}% 附近"}]


# ── R6 美元定期到期比价 ──────────────────────────────────────────────
def rule_usd_deposit(cfg, snap) -> list[dict]:
    dep = cfg["rules"].get("usd_deposit")
    if not dep:
        return []
    from datetime import datetime
    mat = datetime.strptime(dep["maturity"], "%Y-%m-%d").date()
    days = (mat - date.today()).days
    if 0 <= days <= 30:
        return [{"rule": "usd_deposit", "level": "info",
                 "message": f"汇丰香港美元定期 ${dep['amount_usd']}({dep['rate']}%) {dep['maturity']} 到期(还{days}天)：两边实地比价——美元短端≥3.5%续美元货基/定期；否则转港元货基(注意HIBOR仅2.85%，名义4%可能落空)"}]
    return []


# ── R7 回踩加码提醒(规则化，不主观择时) ──────────────────────────────
def rule_dip_buy(cfg, snap) -> list[dict]:
    dip = cfg["rules"].get("dip_buy")
    if not dip:
        return []
    return [{"rule": "dip_buy", "level": "info",
             "message": f"回踩加码规则：{dip['index']} 回踩 {dip['zone']} 区间时，{dip['action']}（被动触发，不主观择时）"}]


# ── R3 定投时点提醒 ──────────────────────────────────────────────────
def rule_dca(cfg, snap) -> list[dict]:
    today = date.today()
    out = []
    for plan in cfg["rules"].get("dca") or []:
        sym, usd, day = plan["symbol"], plan["usd"], plan["day"]
        if today.day <= day:
            out.append({"rule": "dca", "level": "info",
                        "message": f"本月 {sym} 定投 ${usd}：建议 {today.month}月{day}日 执行（还有 {day-today.day} 天）"})
        else:
            out.append({"rule": "dca", "level": "info",
                        "message": f"本月 {sym} 定投 ${usd}：{day}日 已过，确认是否已投；否则尽快补投"})
    return out


# ── R4 闲置资金探测 ──────────────────────────────────────────────────
def rule_idle_cash(cfg, snap) -> list[dict]:
    if snap is None:
        return []
    r = cfg["rules"]
    cash = snap["domestic_cash_cny"] or 0
    debt = snap["total_debt_cny"] or 0
    floor = r["reserve_floor_cny"]
    activatable = cash - floor - debt
    if activatable >= r["idle_alert_cny"]:
        annual = activatable * 0.02  # 粗估转2%理财年收益
        return [{"rule": "idle_cash", "level": "warn",
                 "message": f"约 ¥{activatable:,.0f} 活期在「睡觉」，转2-2.5%灵活理财/大额存单年增收约 ¥{annual:,.0f}（一年内不用的放大额存单；走非汇丰，备用金那部分仍留T+0）"}]
    return [{"rule": "idle_cash", "level": "info",
             "message": f"活期可激活额度 ¥{max(0,activatable):,.0f}，低于提示阈值，暂不需调整"}]


ALL_RULES = [rule_credit_card, rule_hsbc_threshold, rule_equity_allocation,
             rule_idle_cash, rule_usd_deposit, rule_dca, rule_dip_buy]


def run(db_path: str | None = None) -> list[dict]:
    cfg = _cfg()
    db = db_path or cfg["paths"]["db"]
    conn = connect(db)
    snap = _latest_snapshot(conn)

    alerts: list[dict] = []
    for rule in ALL_RULES:
        alerts.extend(rule(cfg, snap))

    # 写入 alerts 表（先清旧的未解决告警，避免重复堆积）
    conn.execute("DELETE FROM alerts WHERE resolved=0")
    conn.executemany(
        "INSERT INTO alerts (rule, level, message) VALUES (?,?,?)",
        [(a["rule"], a["level"], a["message"]) for a in alerts],
    )
    conn.commit()
    return alerts


if __name__ == "__main__":
    alerts = run()
    print(f"═══ 告警引擎：{len(alerts)} 条 ═══\n")
    order = {"danger": 0, "warn": 1, "info": 2}
    for a in sorted(alerts, key=lambda x: order[x["level"]]):
        print(f"{LEVELS[a['level']]} [{a['rule']}] {a['message']}")

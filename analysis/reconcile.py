"""
快照×流水对账：把"存了多少"(资产快照) 和 "花了多少"(流水) 咬合起来。

核心等式（一段时间内）：
    Δ净资产 ≈ 收入 − 消费支出 − 转账/还款外流 + 投资盈亏 ± 未捕获

对账揪出"待解释差额"：差额大 → 有流水没覆盖的支出(直连卡大额) / 投资盈亏 / 重复计账。
这是从"两张各说各话的表"变成"每一分钱去向都有交代"的关键。

用法：
    python analysis/reconcile.py 2026-05-03 2026-06-11
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.models import connect
from core.evolution_log import log_evolution, default_log_path, PROJECT

RECON_VERSION = "recon-v1"  # 对账口径版本：洋葱剥离+内部转账剔除+工资台账摊

TRANSFER_CATS = ("转账", "信用借还")  # 非消费：转账/信用卡还款，单列不计入"消费"
INTERNAL_CATS = ("内部转账",)         # 夫妻家内挪钱：净资产不变，既不算收入也不算消费


def ms(date_str):
    import datetime
    return int(datetime.datetime.strptime(date_str, "%Y-%m-%d").timestamp() * 1000)


def reconcile(start: str, end: str, db=None):
    cfg_db = db or str(Path(__file__).parent.parent / "data" / "finance.db")
    conn = connect(cfg_db)
    s0, s1 = ms(start), ms(end)

    def snap(date):
        return conn.execute("SELECT total_assets_cny t, total_debt_cny d FROM snapshots WHERE date=?", (date,)).fetchone()
    a, b = snap(start), snap(end)
    if not a or not b:
        print(f"⚠️ 缺快照：{start}={'有' if a else '无'} / {end}={'有' if b else '无'}")
        return
    net0, net1 = a["t"] - a["d"], b["t"] - b["d"]
    d_net = round(net1 - net0, 2)

    # 窗口内流水
    rows = conn.execute("""
        SELECT 收支方向, 分类, 金额, 商户名称, 数据来源, 支付方式,
               strftime('%Y-%m-%d',交易时间/1000,'unixepoch','localtime') d
        FROM transactions WHERE 交易时间>=? AND 交易时间<?
    """, (s0, s1)).fetchall()

    flow_income = round(sum(r["金额"] for r in rows
                            if r["收支方向"] == "收入" and r["分类"] not in INTERNAL_CATS), 2)
    spend = round(sum(-r["金额"] for r in rows if r["收支方向"] == "支出"
                      and r["分类"] not in TRANSFER_CATS and r["分类"] not in INTERNAL_CATS), 2)
    transfer = round(sum(-r["金额"] for r in rows if r["收支方向"] == "支出" and r["分类"] in TRANSFER_CATS), 2)
    internal = round(sum(abs(r["金额"]) for r in rows if r["分类"] in INTERNAL_CATS), 2)

    # 工资收入：流水里没有，从 income 台账按窗口天数比例摊
    import calendar, datetime as _dt
    salary, missing = 0.0, []
    d0, d1 = _dt.datetime.strptime(start, "%Y-%m-%d"), _dt.datetime.strptime(end, "%Y-%m-%d")
    y, m = d0.year, d0.month
    while (y, m) <= (d1.year, d1.month):
        dim = calendar.monthrange(y, m)[1]
        ms0, me0 = _dt.datetime(y, m, 1), _dt.datetime(y, m, dim)
        ov = (min(d1, me0) - max(d0, ms0)).days + 1
        frac = max(0, ov) / dim
        mk = f"{y:04d}-{m:02d}"
        got = conn.execute("SELECT COALESCE(SUM(net_cny),0) s, COUNT(*) c FROM income WHERE month=?", (mk,)).fetchone()
        if got["c"] == 0:
            missing.append(mk)
        else:
            salary += got["s"] * frac
        m = m % 12 + 1
        if m == 1:
            y += 1
    salary = round(salary, 2)

    # 大额事件(月子/月嫂等，不在账单)
    ev = conn.execute("""SELECT COALESCE(SUM(CASE WHEN direction='支出' THEN amount_cny ELSE 0 END),0) o,
                                COALESCE(SUM(CASE WHEN direction='收入' THEN amount_cny ELSE 0 END),0) i
                         FROM large_events WHERE date>=? AND date<=?""", (start, end)).fetchone()
    big_out, big_in = round(ev["o"], 2), round(ev["i"], 2)

    total_income = round(salary + flow_income + big_in, 2)
    flow_net = round(total_income - spend - transfer - big_out, 2)
    gap = round(d_net - flow_net, 2)

    print(f"═══ 对账 {start} → {end} ═══")
    print(f"  净资产: {net0:,.0f} → {net1:,.0f}   Δ = {d_net:+,.2f}")
    print(f"  收入: 工资(台账摊) {salary:,.0f} + 流水收入 {flow_income:,.0f} = {total_income:,.0f}")
    print(f"  支出: 消费 {spend:,.0f} + 转账/还款 {transfer:,.0f} + 大额事件 {big_out:,.0f}")
    if internal:
        print(f"  （夫妻内部转账 {internal:,.0f} 已剔除，不计收入/消费）")
    print(f"  收支净额 = {flow_net:+,.2f}")
    print(f"  ⚠️ 待解释差额 = Δ净资产 − 收支净额 = {gap:+,.2f}")
    if missing:
        print(f"     ⚠️ 缺收入数据的月份：{', '.join(missing)}（含户主B全部收入）")
    print(f"     差额来源：户主B日常消费/投资盈亏/月份未对齐/其他未录大额")

    # 消费 top 分类
    print(f"\n  ── 消费 by 分类 ──")
    cats = {}
    for r in rows:
        if r["收支方向"] == "支出" and r["分类"] not in TRANSFER_CATS:
            k = r["分类"] or "未分类"
            cats[k] = cats.get(k, 0) - r["金额"]
    for k, v in sorted(cats.items(), key=lambda x: -x[1])[:8]:
        print(f"     {k:8s} {v:>10,.0f}")

    # 大额 top
    print(f"\n  ── 大额支出 TOP10 ──")
    big = sorted([r for r in rows if r["收支方向"] == "支出"], key=lambda r: r["金额"])[:10]
    for r in big:
        print(f"     {r['d']}  {(-r['金额']):>9,.0f}  {r['商户名称'][:22]:22s} [{r['数据来源']}]")

    # 疑似重复：同日+同额+同支付方式 出现≥2次
    print(f"\n  ── 疑似重复(同日同额同卡≥2次) ──")
    seen, dups = {}, []
    for r in rows:
        if r["收支方向"] != "支出":
            continue
        key = (r["d"], round(r["金额"], 2), r["支付方式"])
        seen.setdefault(key, []).append(r["商户名称"])
    found = False
    for (d, amt, pm), names in seen.items():
        if len(names) >= 2:
            found = True
            print(f"     {d}  ¥{-amt:,.0f} ×{len(names)}  {pm[:18]}  ← {' / '.join(n[:14] for n in names)}")
    if not found:
        print("     无")

    # 自进化留痕：对账差异(待解释差额)、净资产变化、收支净额、缺收入月份数
    try:
        rid = f"recon-{start}_{end}"
        note = f"{start}->{end}"
        log_evolution(default_log_path(), PROJECT, "recon_gap", gap,
                      param_version=RECON_VERSION, run_id=rid, note=note)
        log_evolution(default_log_path(), PROJECT, "net_worth_delta", d_net,
                      param_version=RECON_VERSION, run_id=rid, note=note)
        log_evolution(default_log_path(), PROJECT, "flow_net", flow_net,
                      param_version=RECON_VERSION, run_id=rid, note=note)
        log_evolution(default_log_path(), PROJECT, "recon_missing_income_months",
                      len(missing), param_version=RECON_VERSION, run_id=rid,
                      note=",".join(missing) if missing else "")
    except Exception as e:  # 留痕失败绝不影响对账结果
        print(f"   (evolution_log skip: {e})")

    return {"d_net": d_net, "income": total_income, "spend": spend, "transfer": transfer,
            "internal": internal, "flow_net": flow_net, "gap": gap}


if __name__ == "__main__":
    start = sys.argv[1] if len(sys.argv) > 1 else "2026-05-03"
    end = sys.argv[2] if len(sys.argv) > 2 else "2026-06-11"
    reconcile(start, end)

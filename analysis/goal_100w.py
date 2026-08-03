"""
「2年存够100w」缺口测算：把目标拆成"靠省(月度储蓄)"和"靠投(资产增值)"两条腿。

模型：净资产终值 = 现有净资产×(1+r)^N + 月储蓄的年金终值
    FV = NW0*(1+m)^N + S * ((1+m)^N - 1)/m
    其中 m=月化收益率(r年化/12)，N=月数，S=每月储蓄。

口径假设（都可改，命令行覆盖）：
- 现有净资产 NW0：实拍 ¥580,000
- 月储蓄 S：家庭实发¥30,000 − 典型日常≈¥20,000 ≈ ¥10,000（保守、剔一次性）
- 年化收益 r：按当前配置混合 ≈3.3%（现金36%@2% + 稳健54%@3% + 权益8%→15%@7% + 境外2%）
- 年终奖 bonus：未知，作为额外年度注入（默认0，需用户填）

用法：
    python analysis/goal_100w.py
    python analysis/goal_100w.py --save 13000 --return 4.5 --bonus 60000
"""
from __future__ import annotations
import argparse
from datetime import datetime

# ── 2年存够100w 计划参数（推荐路径，第一步缺口测算定案；可版控、非密钥）──
PLAN = {
    "target": 1_000_000,
    "start_date": "2026-06-11",   # 首个干净实拍点
    "start_net": 580000,          # 起点净资产（固定基线，目标线不随盘点漂移）
    "deadline": "2028-06-11",     # 24个月
    "monthly_save": 13000,        # 月存目标（现10.9k + 外食省~3k）
    "annual_return_pct": 3.3,     # 混合年化（保守配置；现金挪理财后）
    "annual_bonus": 70000,        # 年终奖（6-10万取中）
    "bonus_months": ["2027-02", "2028-02"],  # 年终奖到账月（春节后）
}

# ── 年终奖三档悲观线（对抗审查要求：别只画达标版，把"年终奖谈崩"的下行也画出来）──
# 月存与收益率锁定，只动年终奖这个最不可控、占缺口约 1/3 的变量。
SCENARIOS = [
    {"key": "base", "label": "达标线·年终奖7万", "bonus": 70000, "color": "#5b9dff"},
    {"key": "mid",  "label": "悲观·年终奖5万", "bonus": 50000, "color": "#f5c451"},
    {"key": "low",  "label": "悲观·零年终奖", "bonus": 0,     "color": "#ff6b6b"},
]


def trajectory(plan: dict | None = None) -> list[dict]:
    """生成月度目标净资产曲线：[{date, month, target_net}]，从起点到 deadline。"""
    p = plan or PLAN
    m = p["annual_return_pct"] / 100 / 12
    d0 = datetime.strptime(p["start_date"], "%Y-%m-%d")
    end = datetime.strptime(p["deadline"], "%Y-%m-%d")
    bonus = set(p["bonus_months"])
    pts = [{"date": p["start_date"], "month": d0.strftime("%Y-%m"), "target_net": round(p["start_net"], 2)}]
    bal = p["start_net"]
    y, mo = d0.year, d0.month
    while (y, mo) < (end.year, end.month):
        mo += 1
        if mo > 12:
            mo = 1; y += 1
        bal = bal * (1 + m) + p["monthly_save"]
        ym = f"{y:04d}-{mo:02d}"
        if ym in bonus:
            bal += p["annual_bonus"]
        pts.append({"date": f"{ym}-11", "month": ym, "target_net": round(bal, 2)})
    return pts


def on_track(actual_net: float, actual_month: str, plan: dict | None = None) -> dict:
    """给定最新实拍净资产+月份，对比目标线，返回领先/落后。"""
    traj = trajectory(plan)
    tgt = next((t["target_net"] for t in traj if t["month"] == actual_month), None)
    if tgt is None:  # 实拍月超出目标线范围，取最近的
        tgt = min(traj, key=lambda t: abs((datetime.strptime(t["month"] + "-01", "%Y-%m-%d")
                                           - datetime.strptime(actual_month + "-01", "%Y-%m-%d")).days))["target_net"]
    diff = round(actual_net - tgt, 2)
    return {"target_net": round(tgt, 2), "actual_net": round(actual_net, 2),
            "diff": diff, "ahead": diff >= 0,
            "progress_pct": round((actual_net - (plan or PLAN)["start_net"]) /
                                  ((plan or PLAN)["target"] - (plan or PLAN)["start_net"]) * 100, 1)}


def scenarios(plan: dict | None = None) -> list[dict]:
    """年终奖三档轨迹：达标线(7万)/悲观中(5万)/悲观低(零)。月存与收益率不变，只动年终奖。
    返回 [{key,label,color,annual_bonus,end_net,hit,gap,points:[{date,month,target_net}]}]。"""
    p = plan or PLAN
    out = []
    for sc in SCENARIOS:
        sp = {**p, "annual_bonus": sc["bonus"]}
        pts = trajectory(sp)
        end = pts[-1]["target_net"]
        out.append({
            "key": sc["key"], "label": sc["label"], "color": sc["color"],
            "annual_bonus": sc["bonus"], "end_net": round(end, 2),
            "hit": end >= p["target"], "gap": round(p["target"] - end, 2),
            "points": pts,
        })
    return out


def fv(nw0, monthly_save, annual_return_pct, months, annual_bonus=0.0):
    m = annual_return_pct / 100 / 12
    bal = nw0
    for i in range(1, months + 1):
        bal = bal * (1 + m) + monthly_save
        if i % 12 == 0:               # 每满12个月注入一次年终奖
            bal += annual_bonus
    return bal


def required_monthly_save(nw0, annual_return_pct, months, target, annual_bonus=0.0):
    """给定收益率+年终奖，反解每月需存多少才到 target。"""
    m = annual_return_pct / 100 / 12
    grown_nw = nw0 * (1 + m) ** months
    # 年终奖终值
    bonus_fv = 0.0
    for k in range(1, months // 12 + 1):
        bonus_fv += annual_bonus * (1 + m) ** (months - 12 * k)
    annuity = ((1 + m) ** months - 1) / m if m else months
    return (target - grown_nw - bonus_fv) / annuity


def required_return(nw0, monthly_save, months, target, annual_bonus=0.0):
    """给定月储蓄，二分搜索需要的年化收益率。"""
    lo, hi = -5.0, 60.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if fv(nw0, monthly_save, mid, months, annual_bonus) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nw0", type=float, default=580000)
    ap.add_argument("--save", type=float, default=10000, dest="save")
    ap.add_argument("--return", type=float, default=3.3, dest="ret")
    ap.add_argument("--months", type=int, default=24)
    ap.add_argument("--target", type=float, default=1_000_000)
    ap.add_argument("--bonus", type=float, default=0.0)
    a = ap.parse_args()

    gap = a.target - a.nw0
    print(f"═══ 2年存够100w · 缺口测算 ═══\n")
    print(f"起点净资产 ¥{a.nw0:,.0f} → 目标 ¥{a.target:,.0f}（{a.months}个月）")
    print(f"绝对缺口 ¥{gap:,.0f}  ≈ ¥{gap/a.months:,.0f}/月（若0收益0增值，纯靠存）\n")

    # 基准情形
    end = fv(a.nw0, a.save, a.ret, a.months, a.bonus)
    from_save = a.save * a.months
    from_bonus = a.bonus * (a.months // 12)
    from_invest = end - a.nw0 - from_save - from_bonus
    print(f"【基准情形】月存 ¥{a.save:,.0f}｜年化 {a.ret}%｜年终奖 ¥{a.bonus:,.0f}×{a.months//12}")
    print(f"  2年后净资产 ≈ ¥{end:,.0f}  →  {'✅达标' if end>=a.target else f'❌缺 ¥{a.target-end:,.0f}'}")
    print(f"  来源拆解：靠省 ¥{from_save:,.0f} + 年终奖 ¥{from_bonus:,.0f} + 靠投增值 ¥{from_invest:,.0f} + 起点 ¥{a.nw0:,.0f}\n")

    # 反解1：维持收益率，需月存多少
    need_save = required_monthly_save(a.nw0, a.ret, a.months, a.target, a.bonus)
    print(f"【若锁定年化{a.ret}%+年终奖¥{a.bonus:,.0f}】要达标需月存 ¥{need_save:,.0f}"
          f"（比现在{'多' if need_save>a.save else '少'} ¥{abs(need_save-a.save):,.0f}/月）")

    # 反解2：维持月储蓄，需多少收益率
    need_ret = required_return(a.nw0, a.save, a.months, a.target, a.bonus)
    print(f"【若锁定月存¥{a.save:,.0f}+年终奖¥{a.bonus:,.0f}】要达标需年化 {need_ret:.1f}%"
          f"（当前配置约3.3%，{need_ret:.1f}%意味着{'需大幅加权益/承压' if need_ret>5 else '可达'}）\n")

    # 年终奖三档悲观线（锁定当前月存与收益率，只动年终奖）
    print(f"\n【年终奖三档·锁定月存¥{a.save:,.0f}+年化{a.ret}%】")
    for sc in scenarios({**PLAN, "monthly_save": a.save, "annual_return_pct": a.ret}):
        mark = "✅达标" if sc["hit"] else f"❌缺 ¥{sc['gap']:,.0f}"
        print(f"  {sc['label']:<14} → 2年后 ¥{sc['end_net']:,.0f}  {mark}")
    print()

    # 敏感性：月存 × 年化 网格，看哪些组合达标
    print("【敏感性：2年后净资产（万元）｜行=月存 列=年化】")
    saves = [8000, 10000, 13000, 16000, 20000]
    rets = [2, 3.3, 5, 7, 9]
    print("  月存\\年化  " + "  ".join(f"{r:>5}%" for r in rets))
    for s in saves:
        cells = []
        for r in rets:
            e = fv(a.nw0, s, r, a.months, a.bonus) / 10000
            mark = "✅" if e * 10000 >= a.target else "  "
            cells.append(f"{e:>5.0f}{mark}")
        print(f"  ¥{s:>6,}  " + " ".join(cells))
    print("\n  （✅=达到100w；年终奖按上面 --bonus 参数计入）")


if __name__ == "__main__":
    main()

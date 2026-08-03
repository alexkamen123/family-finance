"""
月度消费复盘 v2：多级口径剥离 + 精细分类(大类/子类) + 境外单列 + 叙事发现。

借鉴 openclaw 5月报告的洋葱式口径，结合我们的两级精细分类(LLM分好写回飞书)：
  总消费 → 剔境外旅游 → 境内日常 → 剔一次性大件 → 真实日常
分类优先用飞书已精细化的 大类+子类；未精细化的月份用关键词兜底。

用法：
    python analysis/monthly_review.py            # 最新有数据的月
    python analysis/monthly_review.py 2026-05
"""
from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.models import connect
from analysis.goal_100w import on_track, PLAN
from core.evolution_log import log_evolution, default_log_path, PROJECT

NONSPEND = ("转账", "信用借还", "内部转账")  # 转账类/信用还款/夫妻内部转账，均不计消费
SOCIAL = ("人情社交",)                  # 新大类里的转账/红包，单列不计消费
LARGE = 3000                            # 一次性大件阈值
ASSET_CATS = ("黄金珠宝",)              # 资产转换大类：黄金=现金换实物资产，不算"花掉"、不减净值
# 「大件蓄水池」虚拟摊销（不开真账户，只在复盘里记一笔账）：
RESERVE_BIG = 3000                      # 每月给不规则大件预留的摊销预算（稳态估~¥26k/年）
TARGET_SAVE = 8618                      # 目标净存/月硬底线 = 月存1.1w − 大件摊销3k（达标线，见 goal_100w）
REVIEW_VERSION = "mr-100w-v1"          # 复盘口径版本（把自进化指标归因到本套大件识别/净存底线口径）
# 境外标记（商户）
OVERSEAS = ["(HK)", "(HONG", "MTR", "ALIPAYHK", "老铺黄金", "LANE CRAWFORD",
            "MUSIC STATION", "HOPEGOO", "SUICA", "(JP)", "(US)", "(MO)"]

# 关键词兜底分类（大类名与 LLM 体系对齐），仅用于未精细化的月份
KW = [
    ("数码电器", ["美的", "小米", "华为", "苹果", "apple", "格力", "海尔", "戴森", "数码", "电器", "京东"]),
    ("母婴育儿", ["妇儿", "母婴", "奶粉", "纸尿裤", "婴", "孕", "贝亲", "好奇", "托育", "早教"]),
    ("医疗健康", ["医院", "药房", "药店", "医疗", "诊所", "体检", "口腔"]),
    ("运动健身", ["健身", "超鹿", "keep", "游泳", "瑜伽"]),
    ("餐饮", ["餐饮", "渔村", "宝隆纳", "抖音生活", "美团", "饿了么", "海底捞", "星巴克", "瑞幸",
            "面", "粥", "茶", "咖啡", "烤", "火锅", "餐厅", "酒楼", "包点", "水果", "肠粉"]),
    ("交通", ["滴滴", "羊城通", "哈啰", "出行", "地铁", "公交", "高铁", "12306", "加油", "停车", "顺丰"]),
    ("日用百货", ["唯品会", "淘宝", "天猫", "拼多多", "全家", "7-eleven", "便利店", "超市",
                "沃尔玛", "山姆", "盒马", "百货", "citybox"]),
    ("服饰美妆", ["优衣库", "欧莱雅", "美妆", "服饰", "zara", "uniqlo", "化妆"]),
    ("文教娱乐", ["电影", "视频", "会员", "订阅", "书", "ktv", "游戏", "月之暗面", "openai", "claude", "deepseek"]),
    ("黄金珠宝", ["黄金", "金饰", "周大福", "周生生", "老铺", "珠宝"]),
]


def kw_cat(merchant, desc):
    t = f"{merchant} {desc}".lower()
    for c, kws in KW:
        if any(k.lower() in t for k in kws):
            return c
    return "其他"


def is_overseas(merchant, subcat):
    if subcat and "境外" in subcat:
        return True
    t = (merchant or "").upper()
    return any(m.upper() in t for m in OVERSEAS)


def fmt_pct(cur, prev):
    return f"{(cur-prev)/prev*100:+.0f}%" if prev else "—"


def review(month=None, db=None):
    conn = connect(db or str(Path(__file__).parent.parent / "data" / "finance.db"))
    months = [r[0] for r in conn.execute(
        "SELECT DISTINCT strftime('%Y-%m',交易时间/1000,'unixepoch','localtime') m FROM transactions ORDER BY m")]
    if not months:
        print("无流水"); return
    cur = month or months[-1]
    prev = months[months.index(cur) - 1] if months.index(cur) > 0 else None

    def load(m):
        if not m:
            return []
        rows = conn.execute("""SELECT 金额,分类,子类,商户名称,商品描述,收支方向,数据来源,
            strftime('%Y-%m-%d',交易时间/1000,'unixepoch','localtime') d
            FROM transactions WHERE strftime('%Y-%m',交易时间/1000,'unixepoch','localtime')=?""", (m,)).fetchall()
        out = []
        for r in rows:
            if r["收支方向"] != "支出" or r["分类"] in NONSPEND:
                continue
            # 优先精细分类(有子类=已LLM分类)，否则关键词兜底
            if r["子类"]:
                cat, sub = r["分类"], r["子类"]
            else:
                cat, sub = kw_cat(r["商户名称"], r["商品描述"] or ""), ""
            if cat in SOCIAL:
                continue  # 人情社交单列
            out.append({"amt": -r["金额"], "cat": cat, "sub": sub, "merchant": r["商户名称"],
                        "d": r["d"], "oversea": is_overseas(r["商户名称"], sub)})
        return out

    cr, pr = load(cur), load(prev)

    def layers(rows):
        total = sum(x["amt"] for x in rows)
        oversea = sum(x["amt"] for x in rows if x["oversea"])
        domestic = total - oversea
        big = sum(x["amt"] for x in rows if x["amt"] >= LARGE and not x["oversea"])
        real = domestic - big
        return total, oversea, domestic, big, real

    t, ov, dom, big, real = layers(cr)
    _, _, dom_p, _, real_p = layers(pr)
    events = conn.execute("SELECT COALESCE(SUM(amount_cny),0) s FROM large_events WHERE direction='支出' AND strftime('%Y-%m',date)=?", (cur,)).fetchone()["s"]

    print(f"═══ {cur} 月度消费复盘（vs {prev or '—'}）═══\n")
    print("【多级口径剥离】")
    print(f"  总消费支出        {t:>10,.0f}")
    print(f"  − 境外旅游        {ov:>10,.0f}")
    print(f"  = 境内日常        {dom:>10,.0f}   (上月 {dom_p:,.0f}, 环比 {fmt_pct(dom,dom_p)})")
    print(f"  − 一次性大件      {big:>10,.0f}")
    print(f"  = 真实日常        {real:>10,.0f}   (上月 {real_p:,.0f}, 环比 {fmt_pct(real,real_p)})  ← 最可比")
    if events:
        print(f"  另:大额台账(月子/月嫂等,不在账单) {events:,.0f}")

    # 钱花哪(境内日常, 大类+子类)
    bycat, sub = defaultdict(float), defaultdict(lambda: defaultdict(float))
    bycat_p = defaultdict(float)
    for x in cr:
        if x["oversea"]:
            continue
        bycat[x["cat"]] += x["amt"]; sub[x["cat"]][x["sub"] or "—"] += x["amt"]
    for x in pr:
        if not x["oversea"]:
            bycat_p[x["cat"]] += x["amt"]
    print(f"\n【钱花哪了 · 境内日常 ¥{dom:,.0f}（大类→子类）】")
    print(f"{'大类':10s}{'金额':>8s}{'占比':>6s}{'环比':>9s}  子类")
    for k, v in sorted(bycat.items(), key=lambda kv: -kv[1]):
        subs = " · ".join(f"{sk}{sv:,.0f}" for sk, sv in sorted(sub[k].items(), key=lambda x: -x[1])[:3])
        print(f"{k:10s}{v:>8,.0f}{v/dom*100:>5.0f}%{v-bycat_p.get(k,0):>+9,.0f}  {subs}")

    # 主要消费示例（每个大类的真实商户，体感更强）
    def clean(m, d):
        s = (m or "").strip()
        for p in ("跨行消费", "跨行二维码支付", "跨行无卡消费", "网银在线", "美团支付", "抖音支付", "财付通", "快捷支付", "云闪付消费"):
            if s.startswith(p):
                s = s[len(p):].lstrip("，,、/ ")
        if "**" in s and d:           # 商户打码→用商品描述
            s = d.strip()
        # 保留英文音译尾巴——OCR中文名可能误读(如"禄婶肠粉"实为鲁海肠捞饭 LU SEA INTESTINE RICE)，英文反而帮认店名
        return s[:28]
    print(f"\n【主要消费示例】")
    rows_cr = conn.execute("""SELECT 金额,分类,子类,商户名称,商品描述,数据来源,
        strftime('%Y-%m-%d',交易时间/1000,'unixepoch','localtime') d
        FROM transactions WHERE 收支方向='支出' AND strftime('%Y-%m',交易时间/1000,'unixepoch','localtime')=?""", (cur,)).fetchall()
    by = defaultdict(list)
    for r in rows_cr:
        if r["分类"] in NONSPEND or r["分类"] in SOCIAL or is_overseas(r["商户名称"], r["子类"]):
            continue
        by[r["分类"]].append(r)
    for cat, v in sorted(bycat.items(), key=lambda kv: -kv[1])[:8]:
        # 同商户同额合并计 ×N（暴露疑似重复）
        agg = defaultdict(lambda: [0, 0])
        for r in by.get(cat, []):
            key = (clean(r["商户名称"], r["商品描述"]), round(-r["金额"]))
            agg[key][0] += -r["金额"]; agg[key][1] += 1
        tops = sorted(agg.items(), key=lambda x: -x[1][0])[:4]
        ex = " · ".join(f"{n}¥{amt:,.0f}" + (f"(×{c}疑重)" if c > 1 else "") for (n, _u), (amt, c) in tops)
        print(f"  {cat}: {ex}")

    # ── 大件识别：把不规则大件从日常拎出来，资产转换(黄金)单独标、对照摊销预算 ──
    bigs = sorted([x for x in cr if x["amt"] >= LARGE and not x["oversea"]], key=lambda x: -x["amt"])
    big_asset = sum(x["amt"] for x in bigs if x["cat"] in ASSET_CATS)              # 黄金=资产转换
    big_spent = big - big_asset                                                   # 真花掉的大件
    ov_asset = sum(x["amt"] for x in cr if x["oversea"] and x["cat"] in ASSET_CATS)  # 境外黄金(如老铺)也是资产
    ov_spent = ov - ov_asset
    over = big_spent - RESERVE_BIG
    tag = f"超预算 ¥{over:,.0f} → 这月大件吃掉了储蓄" if over > 0 else f"省下 ¥{-over:,.0f} → 可计入真实储蓄"
    print(f"\n【大件识别 · 不规则大件 vs 摊销预算 ¥{RESERVE_BIG:,}/月】")
    print(f"  本月真花掉的大件  ¥{big_spent:>8,.0f}  {tag}")
    if big_asset + ov_asset:
        print(f"  资产转换(黄金等)  ¥{big_asset + ov_asset:>8,.0f}  现金换实物资产、不减净值、不算花掉")
    for x in bigs:
        mark = "〔资产转换〕" if x["cat"] in ASSET_CATS else ""
        print(f"  {x['d']} ¥{x['amt']:>8,.0f}  {x['merchant'][:22]:22s} [{x['cat']}/{x['sub']}] {mark}")
    # 境外
    ovs = sorted([x for x in cr if x["oversea"]], key=lambda x: -x["amt"])
    if ovs:
        print(f"\n【境外旅游 ¥{ov:,.0f}】 " + ", ".join(f"{x['merchant'][:14]}¥{x['amt']:.0f}" for x in ovs[:6]))

    # 收入上下文
    salary = conn.execute("SELECT COALESCE(SUM(net_cny),0) s FROM income WHERE month=?", (cur,)).fetchone()["s"]
    print(f"\n【收入上下文】 工资台账 ¥{salary:,.0f} vs 真实日常 ¥{real:,.0f} → " +
          ("打平/有结余" if salary and real <= salary else ("缺工资数据" if not salary else "日常超工资")))

    # 上月是否已精细分类(有子类数据)，决定环比是否可信
    prev_fine = bool(conn.execute(
        "SELECT 1 FROM transactions WHERE 子类!='' AND strftime('%Y-%m',交易时间/1000,'unixepoch','localtime')=? LIMIT 1", (prev,)).fetchone()) if prev else False

    # 叙事发现
    print(f"\n【关键发现】")
    top = sorted(bycat.items(), key=lambda kv: -kv[1])
    if top:
        print(f"  · 最大开支：{top[0][0]} ¥{top[0][1]:,.0f}（占境内日常 {top[0][1]/dom*100:.0f}%）")
    if prev_fine:  # 只有上月也精细分类，环比才作数；"其他"catch-all 不参与
        deltas = sorted(((k, bycat[k] - bycat_p.get(k, 0)) for k in bycat if k != "其他"), key=lambda x: -abs(x[1]))
        if deltas and abs(deltas[0][1]) > 1500:
            print(f"  · 环比最大变化：{deltas[0][0]} {deltas[0][1]:+,.0f}")
    else:
        print(f"  · ⚠️ 上月({prev})未精细分类，分类环比为关键词近似，仅供参考（建议补分类）")
    if bigs:
        print(f"  · {len(bigs)}笔一次性大件共 ¥{sum(x['amt'] for x in bigs):,.0f}（{'/'.join(x['cat'] for x in bigs[:3])}）——非刚需可平滑")
    if ov > 1000:
        print(f"  · 境外旅游 ¥{ov:,.0f} 已单列，不计入日常")
    print(f"  · 真实日常 ¥{real:,.0f} {'未超' if salary and real<=salary else '超过' if salary else 'vs'} 工资 ¥{salary:,.0f}；真正拖净资产的是不在账单的月子/月嫂大额")

    # ── 🎯 离存满 100w：进度 + 下月调整建议 ──
    snap = conn.execute(
        "SELECT date, total_assets_cny, total_debt_cny FROM snapshots ORDER BY date DESC LIMIT 1").fetchone()
    st = None
    if snap:
        net = (snap["total_assets_cny"] or 0) - (snap["total_debt_cny"] or 0)
        st = on_track(net, snap["date"][:7])
        print(f"\n【🎯 离存满 100w】")
        print(f"  最新实拍净资产 ¥{net:,.0f}（{snap['date']}）｜目标 ¥{PLAN['target']/10000:.0f}万 → 还差 ¥{PLAN['target']-net:,.0f}")
        print(f"  进度 {st['progress_pct']}%｜目标线 ¥{st['target_net']:,.0f} → {'领先' if st['ahead'] else '落后'} ¥{abs(st['diff']):,.0f}")

    # 本月净存（剔资产转换：黄金不减净值）+ 调整建议
    print(f"\n【💡 下月调整建议】")
    tips = []
    if salary:
        n_earners = conn.execute("SELECT COUNT(DISTINCT person) FROM income WHERE month=?", (cur,)).fetchone()[0]
        net_save = salary - real - big_spent - ov_spent
        if n_earners < 2:
            tips.append(f"⚠️ 工资台账仅 {n_earners} 人、不全，本月净存(¥{net_save:,.0f})偏低仅供参考，补全后再判定")
        elif net_save >= TARGET_SAVE:
            tips.append(f"本月净存约 ¥{net_save:,.0f} ≥ 目标底线 ¥{TARGET_SAVE:,}✅，超出即真实多存")
        else:
            why = "，主因大件砸的（属预算内波动，看蓄水池摊销是否打平）" if over > 0 else "，需从可变日常找补"
            tips.append(f"本月净存约 ¥{net_save:,.0f} < 目标底线 ¥{TARGET_SAVE:,}（差 ¥{TARGET_SAVE-net_save:,.0f}）{why}")
    else:
        tips.append("缺本月工资数据，净存无法算——先补 income 台账")
    if over > 0:
        tips.append(f"大件超摊销 ¥{over:,.0f}：未来约 {max(1, round(over/RESERVE_BIG))} 个月别再添大件，让 ¥{RESERVE_BIG:,}/月 摊销追平")
    else:
        tips.append(f"本月大件低于摊销 ¥{-over:,.0f}：等于给后面大件先蓄了水，别误当可花的余钱")
    if st and not st["ahead"]:
        tips.append(f"净资产落后目标线 ¥{abs(st['diff']):,.0f}：下月把可变日常压到 ¥8,000（砍大餐/订阅），净存抬到 ~¥10,500 追回")
    elif st and st["ahead"]:
        tips.append("领先目标线，按现节奏走即可；结余优先盘活到 2-2.5% 理财")
    if cur[5:7] in ("11", "12", "01"):
        tips.append("临近年终奖窗口（春节后到账）：年终奖占 100w 缺口约 1/3，提前对齐绩效争取 ≥7 万这条决胜腿")
    for t in tips:
        print(f"  · {t}")

    # ── 自进化指标留痕（与 reconcile.py 同管线；留痕失败绝不影响复盘结果）──
    try:
        rid = f"review-{cur}"
        log_evolution(default_log_path(), PROJECT, "real_daily", round(real, 2),
                      param_version=REVIEW_VERSION, run_id=rid, note=cur)
        log_evolution(default_log_path(), PROJECT, "big_spent", round(big_spent, 2),
                      param_version=REVIEW_VERSION, run_id=rid, note=cur)
        if salary:
            log_evolution(default_log_path(), PROJECT, "net_save",
                          round(salary - real - big_spent - ov_spent, 2),
                          param_version=REVIEW_VERSION, run_id=rid, note=cur)
        if st:
            log_evolution(default_log_path(), PROJECT, "goal_progress_pct", st["progress_pct"],
                          param_version=REVIEW_VERSION, run_id=rid, note=f"net={st['actual_net']:.0f}")
    except Exception as e:  # 留痕失败绝不影响复盘结果
        print(f"   (evolution_log skip: {e})")

    return {"month": cur, "domestic": dom, "real": real, "overseas": ov,
            "big_spent": big_spent, "goal_status": st}


def by_person(month=None, db=None):
    """按人(户主A/户主B)拆开看当月消费：境内日常 + 真实日常 + top大类。
    口径与 review 一致：剔转账类/内部转账/人情社交，剔境外、剔一次性大件。"""
    conn = connect(db or str(Path(__file__).parent.parent / "data" / "finance.db"))
    months = [r[0] for r in conn.execute(
        "SELECT DISTINCT strftime('%Y-%m',交易时间/1000,'unixepoch','localtime') m FROM transactions ORDER BY m")]
    if not months:
        print("无流水"); return
    cur = month or months[-1]
    rows = conn.execute("""SELECT 金额,分类,子类,商户名称,商品描述,收支方向,账单归属方
        FROM transactions WHERE 收支方向='支出'
        AND strftime('%Y-%m',交易时间/1000,'unixepoch','localtime')=?""", (cur,)).fetchall()
    print(f"═══ {cur} 按人拆开 ═══\n")
    for person in ("户主A", "户主B"):
        items = []
        for r in rows:
            if r["账单归属方"] != person or r["分类"] in NONSPEND or r["分类"] in SOCIAL:
                continue
            cat = r["分类"] if r["子类"] else kw_cat(r["商户名称"], r["商品描述"] or "")
            ov = is_overseas(r["商户名称"], r["子类"])
            items.append({"amt": -r["金额"], "cat": cat, "ov": ov})
        total = sum(x["amt"] for x in items)
        oversea = sum(x["amt"] for x in items if x["ov"])
        dom = total - oversea
        big = sum(x["amt"] for x in items if x["amt"] >= LARGE and not x["ov"])
        real = dom - big
        bycat = defaultdict(float)
        for x in items:
            if not x["ov"]:
                bycat[x["cat"]] += x["amt"]
        salary = conn.execute("SELECT COALESCE(SUM(net_cny),0) s FROM income WHERE month=? AND person=?",
                              (cur, person)).fetchone()["s"]
        tops = " · ".join(f"{k}{v:,.0f}" for k, v in sorted(bycat.items(), key=lambda kv: -kv[1])[:4])
        print(f"【{person}】境内日常 ¥{dom:,.0f}｜一次性大件 ¥{big:,.0f}｜真实日常 ¥{real:,.0f}｜工资 ¥{salary:,.0f}")
        print(f"   主要：{tops}\n")
    print("注：内部转账(夫妻互转)、人情社交、转账/还款已剔除；境外、一次性大件(≥¥3000)单列不计真实日常。")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    month = args[0] if args else None
    if "--by-person" in sys.argv:
        by_person(month)
    else:
        review(month)

"""
省钱周报（第一期形态定稿于 2026-07-13，取代纯文本速记周报占用周日 21:00 槽位）。

产出一张卡片发账单群：结论先行文字 + 竖版承诺卡子弹图（手机端大字）+ 速记统计脚注。
承诺卡额度/规则在 config/commitments.yaml，改额度不动代码。

launchd：config/ai.quick-capture-weekly.plist（周日 21:00，WorkingDirectory=主 checkout）。
手动跑：
    python analysis/weekly_review.py --dry-run            # 只打印文字，不出图不发
    python analysis/weekly_review.py --chat receipt       # 发户主A私聊（测试）
    python analysis/weekly_review.py                      # 发账单群（生产）
"""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

FIRST_ISSUE_MONDAY = datetime(2026, 7, 6)  # 第1期覆盖 7/6-7/12


# ── 数据层 ─────────────────────────────────────────────

def _db_path() -> str:
    p = yaml.safe_load(open(ROOT / "config.yaml"))["paths"]["db"]
    return p if Path(p).is_absolute() else str(ROOT / p)


def _conn(db: str | None = None) -> sqlite3.Connection:
    c = sqlite3.connect(db or _db_path())
    c.row_factory = sqlite3.Row
    return c


BASE_WHERE = ("收支方向='支出' AND 分类 NOT IN ('内部转账') "
              "AND 交易状态 NOT LIKE '%退款%' AND 交易状态 != '已吸收'")


def _spend(conn, t0: datetime, t1: datetime, extra: str = "") -> tuple[float, int]:
    row = conn.execute(
        f"SELECT COALESCE(SUM(ABS(金额)),0) s, COUNT(*) n FROM transactions "
        f"WHERE {BASE_WHERE} AND 交易时间>=? AND 交易时间<? {extra}",
        (int(t0.timestamp() * 1000), int(t1.timestamp() * 1000))).fetchone()
    return row["s"], row["n"]


def _spend_dacan(conn, t0: datetime, t1: datetime) -> tuple[float, int]:
    """大餐按「同商户+同日」合计判定≥200，覆盖一次消费拆多笔支付的情况（如先用后付分单）。"""
    rows = conn.execute(
        f"SELECT SUM(ABS(金额)) amt FROM transactions "
        f"WHERE {BASE_WHERE} AND 分类='餐饮' AND 子类 NOT LIKE '%食材%' "
        f"AND 商户名称 NOT LIKE '%山姆%' AND 商户名称 NOT LIKE '%沃尔玛%' "
        f"AND 交易时间>=? AND 交易时间<? "
        f"GROUP BY 商户名称, date(交易时间/1000,'unixepoch','localtime') "
        f"HAVING amt>=200",
        (int(t0.timestamp() * 1000), int(t1.timestamp() * 1000))).fetchall()
    return sum(r["amt"] for r in rows), len(rows)


# 承诺项统计规则（rule 名 → SQL 片段）。山姆商户单独归山姆项，大餐里剔除。
# dining_ge_200 不走这套简单片段，走上面 _spend_dacan 的同商户+同日合计判定。
RULES = {
    "category_fumei": "AND 分类='服饰美妆'",
    "merchant_sam": "AND (商户名称 LIKE '%山姆%' OR 商户名称 LIKE '%沃尔玛%')",
    "merchant_cishen": ("AND (商户名称 LIKE '%希灵%' OR 商户名称 LIKE '%刺身%' "
                        "OR 子类 LIKE '%刺身%')"),
}


def compute(conn, now: datetime) -> dict:
    cfg = yaml.safe_load(open(ROOT / "config" / "commitments.yaml"))
    month0 = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    week1 = now.replace(hour=0, minute=0, second=0, microsecond=0)  # 报告日(周日跑=含当天)
    week0 = week1 - timedelta(days=6)
    week1 = week1 + timedelta(days=1)
    prev_w0, prev_w1 = week0 - timedelta(days=7), week0
    lastm0 = (month0 - timedelta(days=1)).replace(day=1)
    lastm_same = lastm0 + (now - month0)  # 上月同期终点

    month_spent, _ = _spend(conn, month0, now + timedelta(days=1))
    week_spent, week_n = _spend(conn, week0, week1)
    prev_week_spent, _ = _spend(conn, prev_w0, prev_w1)
    lastm_spent, _ = _spend(conn, lastm0, lastm_same + timedelta(days=1))

    items = []
    for it in cfg["items"]:
        if it["rule"] == "dining_ge_200":
            used_amt, used_n = _spend_dacan(conn, month0, now + timedelta(days=1))
        else:
            used_amt, used_n = _spend(conn, month0, now + timedelta(days=1), RULES[it["rule"]])
        items.append({**it, "used_amount": used_amt, "used_count": used_n})

    # 本周最大两笔（归因）
    top = conn.execute(
        f"SELECT 商户名称, ABS(金额) a, 分类 FROM transactions WHERE {BASE_WHERE} "
        f"AND 交易时间>=? AND 交易时间<? ORDER BY ABS(金额) DESC LIMIT 2",
        (int(week0.timestamp() * 1000), int(week1.timestamp() * 1000))).fetchall()

    # 速记统计（吸收原速记周报）
    caps = conn.execute(
        "SELECT status FROM quick_captures WHERE captured_at >= datetime('now','localtime','-7 days')"
    ).fetchall()
    qc_ok = sum(1 for c in caps if c["status"] in ("已入库", "已吸收"))
    qc_failed = sum(1 for c in caps if c["status"] == "识别失败")

    issue = (week0 - FIRST_ISSUE_MONDAY).days // 7 + 1
    return {
        "issue": issue, "week0": week0, "week1": week1 - timedelta(days=1),
        "month_spent": month_spent, "week_spent": week_spent, "week_n": week_n,
        "prev_week_spent": prev_week_spent, "lastm_same_spent": lastm_spent,
        "items": items, "top": [dict(r) for r in top],
        "qc_ok": qc_ok, "qc_failed": qc_failed,
        "month_cap": cfg["month_spend_cap"], "now": now,
    }


# ── 图表层（竖版子弹图，v3 定稿布局） ───────────────────────

def render_chart(d: dict, out: Path) -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyBboxPatch

    plt.rcParams["font.family"] = ["Hiragino Sans GB", "Arial Unicode MS", "sans-serif"]
    plt.rcParams["axes.unicode_minus"] = False
    BASE, USED, TRACK = "#D97730", "#2E9E8A", "#F0E8DA"
    OVER = "#C94F32"
    INK, MUTED, SURFACE, CARD = "#3D3A34", "#8A857C", "#FCFCFB", "#FFFFFF"

    items = d["items"]
    fig = plt.figure(figsize=(6.2, 9.2), dpi=200)
    fig.patch.set_facecolor(SURFACE)
    ax = fig.add_axes([0, 0, 1, 1]); ax.set_xlim(0, 1); ax.set_ylim(0, 1); ax.axis("off")

    now = d["now"]
    ax.text(0.06, 0.965, f"{now.month}月承诺卡", fontsize=26, color=INK, fontweight="bold", va="top")
    ax.text(0.06, 0.925, f"达成进度 · 第{d['issue']}期 · 截至 {now.month}/{now.day}",
            fontsize=13, color=MUTED, va="top")
    ax.text(0.06, 0.895, "青条=已用 · 浅轨=承诺额度 · 橙▲=旧习惯（在轨道外=过去每月超额）",
            fontsize=10.5, color=MUTED, va="top")

    card_h, gap, top = 0.185, 0.022, 0.855
    XL, XR = 0.06, 0.94
    for i, it in enumerate(items):
        cap = it["cap_amount"]
        used = it["used_amount"]
        over = (it["kind"] == "count" and it["used_count"] > it["cap_count"]) or used > cap
        big = (f"{it['used_count']}/{it['cap_count']} 次" if it["kind"] == "count"
               else f"¥{used:,.0f}")
        y1 = top - i * (card_h + gap); y0 = y1 - card_h
        ax.add_patch(FancyBboxPatch((0.035, y0), 0.93, card_h,
                     boxstyle="round,pad=0.008", fc=CARD, ec="#EAE2D4", lw=1, zorder=1))
        ax.text(XL, y1 - 0.020, it["name"], fontsize=16.5, color=INK, fontweight="bold",
                va="top", zorder=3)
        ax.text(XR, y1 - 0.014, big, fontsize=25, color=OVER if over else USED,
                fontweight="bold", ha="right", va="top", zorder=3)
        ax.text(XR, y1 - 0.062, f"已用 ¥{used:,.0f} / 上限 ¥{cap:,}", fontsize=11.5,
                color=MUTED, ha="right", va="top", zorder=3)

        bar_y, bar_h = y0 + 0.052, 0.030
        bw = XR - XL
        ax.add_patch(plt.Rectangle((XL, bar_y), bw, bar_h, fc=TRACK, ec="none", zorder=2))
        if used > 0:
            ax.add_patch(plt.Rectangle((XL, bar_y), bw * min(used / cap, 1), bar_h,
                                       fc=OVER if over else USED, ec="none", zorder=3))
        frac = it["baseline"] / cap
        bx = XL + bw * min(frac, 1.28)
        ax.text(min(bx, XR + 0.02), bar_y - 0.008, "▲", fontsize=13, color=BASE,
                ha="center", va="top", zorder=4)
        btxt = f"旧习惯¥{it['baseline']:,}" + ("（超出额度→）" if frac > 1.28 else "")
        ax.text(XR if frac > 1 else bx, bar_y + bar_h + 0.008, btxt, fontsize=10.5, color=BASE,
                ha="right" if frac > 0.6 else "left", va="bottom", fontweight="bold", zorder=4)
        ax.text(XL, y0 + 0.014, it["note"], fontsize=10.5, color=MUTED, va="bottom", zorder=3)

    ax.text(0.06, 0.022, "口径：大餐≥200剔食材 · 服美=家庭合计 · 山姆按金额 · 额度默认延续下月",
            fontsize=10, color=MUTED, va="bottom")
    out.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out, facecolor=SURFACE)
    plt.close(fig)
    return out


# ── Artifact 网页层（与飞书卡片同 compute() 口径，模板见 weekly_report_template.html）──

ARTIFACT_URL = "https://claude.ai/code/artifact/YOUR-ARTIFACT-UUID"  # 固定URL


def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def render_html(conn, d: dict, out: Path) -> Path:
    """compute() 数据 → 周报网页。纯代码模板填充，不走 LLM。"""
    from string import Template
    import calendar

    now, week0 = d["now"], d["week0"]
    t0, t1 = int(week0.timestamp() * 1000), int((d["week1"] + timedelta(days=1)).timestamp() * 1000)

    # 本周分类合计 + 明细
    cats = conn.execute(
        f"SELECT 分类, SUM(ABS(金额)) s FROM transactions WHERE {BASE_WHERE} "
        f"AND 交易时间>=? AND 交易时间<? GROUP BY 分类 ORDER BY s DESC", (t0, t1)).fetchall()
    rows = conn.execute(
        f"SELECT date(交易时间/1000,'unixepoch','localtime') dt, 商户名称, ABS(金额) a, 商品描述 "
        f"FROM transactions WHERE {BASE_WHERE} AND 交易时间>=? AND 交易时间<? "
        f"ORDER BY a DESC", (t0, t1)).fetchall()

    cat_max = cats[0]["s"] if cats else 1
    cat_rows = "\n".join(
        f'    <div class="cat"><span>{_esc(c["分类"])}</span>'
        f'<div class="cbar" style="width:{max(c["s"] / cat_max * 100, 3):.0f}%"></div>'
        f'<span class="amt">¥{c["s"]:,.0f}</span></div>' for c in cats)

    TOPN = 9
    detail = []
    for r in rows[:TOPN]:
        note = (r["商品描述"] or "")[:22]
        detail.append(f'        <tr><td>{r["dt"][5:]}</td><td>{_esc(r["商户名称"][:18])}</td>'
                      f'<td class="r">¥{r["a"]:,.0f}</td><td>{_esc(note)}</td></tr>')
    if len(rows) > TOPN:
        rest = sum(r["a"] for r in rows[TOPN:])
        detail.append(f'        <tr><td>—</td><td>其余 {len(rows) - TOPN} 笔小额</td>'
                      f'<td class="r">¥{rest:,.0f}</td><td></td></tr>')

    commit_rows, over_names, warn_names = [], [], []
    for i, it in enumerate(d["items"]):
        cap, used = it["cap_amount"], it["used_amount"]
        over = used > cap or (it["kind"] == "count" and it["used_count"] > it["cap_count"])
        if over:
            over_names.append(it["name"])
        elif used >= cap * 0.7:
            warn_names.append(it["name"])
        big = (f'{it["used_count"]} / {it["cap_count"]} 次 · ¥{used:,.0f} / {cap:,}'
               if it["kind"] == "count" else f'¥{used:,.0f} / {cap:,}')
        pct = min(used / cap * 100, 100)
        over_cls = " over" if over else ""
        over_attr = ' class="over"' if over else ""
        bar = ('<div class="bar zero"></div>' if used <= 0 else
               f'<div class="bar{over_cls}" style="width:{pct:.0f}%"></div>')
        commit_rows.append(
            f'    <div class="commit">\n'
            f'      <div><div class="name">{_esc(it["name"])}</div>'
            f'<div class="base">{_esc(it["note"])}</div></div>\n'
            f'      <div class="stat"><b{over_attr}>{big}</b></div>\n'
            f'      <div class="barwrap">{bar}</div>\n    </div>')

    if over_names:
        verdict, verdict_cls = "有承诺项超额：" + "、".join(over_names), " bad"
        headline = "有承诺项超了，看下面红条"
    elif warn_names:
        verdict, verdict_cls = "基本在轨 · 注意 " + "、".join(warn_names), ""
        headline = f"基本在轨，{warn_names[0]}接近上限"
    else:
        verdict, verdict_cls = "四项承诺全部在轨", ""
        headline = "四项承诺全在轨，继续保持"

    top_line = ""
    if d["top"]:
        top_line = "最大两笔：" + "，".join(
            f'<b>{_esc(t["商户名称"][:14])} ¥{t["a"]:,.0f}</b>' for t in d["top"]) + "。"

    # 可选「本周大事」：work/weekly_news_snippet.html 存在则注入（人工维护，发完可删）
    news_file = ROOT / "work" / "weekly_news_snippet.html"
    news_section = ""
    if news_file.exists():
        news_section = ('\n  <section>\n    <h2>本周大事（账本层面）</h2>\n'
                        + news_file.read_text() + '\n  </section>\n')

    days_in_month = calendar.monthrange(now.year, now.month)[1]
    hints = []
    for it in d["items"]:
        if it["kind"] == "count" and it["cap_count"] - it["used_count"] == 1:
            hints.append(f'{it["name"]}只剩 1 次')
        elif it["used_amount"] == 0:
            hints.append(f'{it["name"]}额度未动')
    footer_hint = "下周关注：" + ("；".join(hints[:3]) + "。" if hints else "保持节奏。")

    html = Template((Path(__file__).parent / "weekly_report_template.html").read_text()).substitute(
        issue=d["issue"], headline=headline, verdict=verdict, verdict_cls=verdict_cls,
        period=f'{now.year}年{now.month}月 第{d["issue"]}期'
               f'（{week0.month}/{week0.day} – {d["week1"].month}/{d["week1"].day}）',
        month_spent=f'{d["month_spent"]:,.0f}', week_spent=f'{d["week_spent"]:,.0f}',
        week_n=d["week_n"], wow=_pct(d["week_spent"], d["prev_week_spent"]),
        top_line=top_line, remain=f'{d["month_cap"] - d["month_spent"]:,.0f}',
        month_cap=f'{d["month_cap"]:,}', mom=_pct(d["month_spent"], d["lastm_same_spent"]),
        lastm_same=f'{d["lastm_same_spent"]:,.0f}', month_num=now.month,
        commit_rows="\n".join(commit_rows), cat_rows=cat_rows, detail_rows="\n".join(detail),
        news_section=news_section, footer_hint=footer_hint,
        month_pct=f'{min(d["month_spent"] / d["month_cap"] * 100, 100):.0f}',
        time_pct=f'{now.day / days_in_month * 100:.0f}',
        day_of_month=now.day, days_in_month=days_in_month)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html)
    return out


def weekly_url() -> str:
    """周报网页固定链接：速记服务器 GET /weekly（Tailscale Funnel 公网可达，token 鉴权）。
    headless claude 没有 Artifact 工具（2026-07-20 实测），Artifact 版只在主会话手动刷。"""
    qc = yaml.safe_load(open(ROOT / "config.yaml")).get("quick_capture", {})
    return f"https://192.tail1e9def.ts.net/weekly?k={qc.get('token', '')}"


# ── 文案 + 卡片层 ───────────────────────────────────────

def _pct(cur: float, prev: float) -> str:
    if prev <= 0:
        return "—"
    delta = (cur - prev) / prev * 100
    return f"{'+' if delta >= 0 else '−'}{abs(delta):.0f}%"


def build_text(d: dict) -> str:
    over_items = [it for it in d["items"]
                  if it["used_amount"] > it["cap_amount"]
                  or (it["kind"] == "count" and it["used_count"] > it["cap_count"])]
    warn_items = [it for it in d["items"] if it not in over_items
                  and it["used_amount"] >= it["cap_amount"] * 0.7]
    if over_items:
        verdict = "⚠️ 有承诺项超额：" + "、".join(i["name"] for i in over_items)
    elif warn_items:
        verdict = "基本在轨，注意 " + "、".join(
            f"{i['name']}（¥{i['used_amount']:,.0f}/{i['cap_amount']:,}）" for i in warn_items)
    else:
        verdict = "四项承诺全部在轨 ✅"

    lines = [f"**{verdict}**"]
    lines.append(f"- 本周支出 ¥{d['week_spent']:,.0f}（{d['week_n']}笔，"
                 f"环比上周 {_pct(d['week_spent'], d['prev_week_spent'])}）")
    if d["top"]:
        lines.append("- 大头：" + "，".join(
            f"{t['商户名称'][:10]} ¥{t['a']:,.0f}" for t in d["top"]))
    lines.append(f"- 本月已记录 ¥{d['month_spent']:,.0f}"
                 f"（vs 上月同期 {_pct(d['month_spent'], d['lastm_same_spent'])}）")
    remain = d["month_cap"] - d["month_spent"]
    lines.append(f"- 距全月安全上限 ¥{d['month_cap']:,} 还剩 ¥{remain:,.0f}"
                 f"（底线=月净存 ¥8,000）")
    return "\n".join(lines)


def build_card(d: dict, img_key: str) -> dict:
    note = f"数据=截图速记+已导账单（月中偏低，月账单导入后校正）· 本周速记 {d['qc_ok']} 笔"
    if d["qc_failed"]:
        note += f" · ⚠️{d['qc_failed']} 笔识别失败待人工"
    note += " · 额度在 config/commitments.yaml"
    return {
        "config": {"wide_screen_mode": True},
        "header": {"template": "orange",
                   "title": {"tag": "plain_text",
                             "content": f"📊 卡子家省钱周报 · 第{d['issue']}期"
                                        f"（{d['week0'].month}/{d['week0'].day}-"
                                        f"{d['week1'].month}/{d['week1'].day}）"},
                   "subtitle": {"tag": "plain_text",
                                "content": f"本月已记录 ¥{d['month_spent']:,.0f}"}},
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": build_text(d)}},
            {"tag": "img", "img_key": img_key,
             "alt": {"tag": "plain_text", "content": "承诺卡达成进度"}},
            {"tag": "action", "actions": [{
                "tag": "button", "type": "primary", "url": weekly_url(),
                "text": {"tag": "plain_text", "content": "📊 查看网页版（图表明细）"}}]},
            {"tag": "note", "elements": [{"tag": "plain_text", "content": note}]},
        ],
    }


def main():
    args = sys.argv[1:]
    db = None
    if "--db" in args:
        db = args[args.index("--db") + 1]
    now = datetime.now()
    if "--now" in args:  # 补发指定报告日（如周日任务失败后周一补发第N期）
        now = datetime.strptime(args[args.index("--now") + 1], "%Y-%m-%d").replace(hour=21)
    d = compute(_conn(db), now)

    if "--dry-run" in args:
        print(build_text(d).replace("**", ""))
        for it in d["items"]:
            print(f"  {it['name']}: ¥{it['used_amount']:,.0f}/{it['cap_amount']:,}"
                  f"  {it['used_count']}次" + (f"/{it['cap_count']}" if it["kind"] == "count" else ""))
        return

    if "--html-only" in args:  # 只刷新网页文件，不发卡（测试/手动补发用）
        html = render_html(_conn(db), d, ROOT / "work" / "weekly_report.html")
        print(f"页面已生成 {html} → {weekly_url()[:48]}…")
        return

    from core.send_feishu_file import _token, send_msg
    schema = json.load(open(ROOT / "config" / "intake-schema.json"))
    chat_key = "receipt" if "--chat" in args and args[args.index("--chat") + 1] == "receipt" else "intake"
    chat = schema["chats"][chat_key]

    img = render_chart(d, ROOT / "work" / f"weekly_commit_{now:%Y%m%d}.png")
    tok = _token()
    import requests
    with open(img, "rb") as f:
        r = requests.post("https://open.feishu.cn/open-apis/im/v1/images",
                          headers={"Authorization": f"Bearer {tok}"},
                          data={"image_type": "message"},
                          files={"image": (img.name, f)}, timeout=60).json()
    if r.get("code") != 0:
        raise RuntimeError(f"图片上传失败: {r.get('msg')}")
    send_msg(tok, chat, "interactive", build_card(d, r["data"]["image_key"]))
    print(f"✓ 省钱周报第{d['issue']}期已发 {chat_key}")
    if chat_key == "intake":
        (ROOT / "work" / "last_weekly_sent.txt").write_text(
            f"第{d['issue']}期|报告日{now:%Y-%m-%d}|发出{datetime.now():%Y-%m-%d %H:%M}")

    if chat_key == "intake":  # 正式发群后刷新网页文件（GET /weekly 即时可看，无需发布动作）
        try:
            render_html(_conn(db), d, ROOT / "work" / "weekly_report.html")
            print("✓ 网页版已刷新（速记服务器 /weekly）")
        except Exception as e:
            print(f"⚠️ 网页渲染失败(不阻断): {e}")


if __name__ == "__main__":
    main()

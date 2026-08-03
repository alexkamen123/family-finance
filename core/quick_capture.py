"""
敲背截图速记：单张支付截图 → LLM 识别 → 入库(finance.db+Bitable) → 飞书私聊回执。

定位：速记是低置信度即时信号（无交易单号、数据来源=截图速记），服务「当天看得见」；
月度账单批量导入时由 core/quick_absorb.py 用带单号的正式记录吸收替换，保证不双计。
设计依据见 docs/敲背截图记账PRD.md。

用法（也被 quick_capture_server.py 调用）：
    python core/quick_capture.py <截图路径> [--owner 户主A] [--no-receipt] [--db data/finance.db]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.llm_router import _claude, cfg
from core.models import connect, to_ms

# 与 workflows/classify_month.js 的 TAXONOMY 保持一致（速记只做初判，月度分类会复核）
TAXONOMY = ("餐饮/交通/数码电器/服饰美妆/日用百货/母婴育儿/医疗健康/运动健身/"
            "文教娱乐/居住通讯/人情社交/缴费税费/黄金珠宝/收入/其他")

RECOGNIZE_PROMPT = """你在做家庭记账的支付截图识别。读取这张图片，只输出一个 JSON 数组，不要任何其他文字。
数组每个元素对应截图里的一笔独立支付/订单——绝大多数截图只有一笔，输出单元素数组即可；
订单列表截图里有多笔不同商户/不同次结算的订单时，每笔一个元素，不许合并金额、不许只挑一笔：

[{{
  "是否支付凭证": true/false,   // 是不是一笔支付/收款的凭证(支付成功页/账单详情页/订单页/转账页)
  "金额": 123.45,               // 人民币金额，纯数字
  "收支方向": "支出",           // 支出 或 收入
  "商户名称": "...",            // 收款方/商户
  "商品描述": "...",            // 商品说明，没有则空串
  "支付渠道": "...",            // 微信支付/支付宝/云闪付/银行卡/其他
  "交易时间": "YYYY-MM-DD HH:MM:SS 或 null",  // 截图里有明确时间才填，没有填 null
  "分类": "...",                // 从这个大类体系里选：{taxonomy}
  "子类": "...",                // 分类下的细分，如 快餐外卖/网约车，猜不出填空串
  "置信": "高/中/低"
}}]

规则：
- 「先用后付/确认收货后再付款/待付款」的订单：实付款¥0 不等于没花钱，这笔钱最终要付出去——
  「金额」填该订单的应付金额，并在「商品描述」末尾追加「[先用后付]」标注。
- 同一商户同一次结算的多个商品算一笔（金额=该笔实付合计）；不同商户或分开结算的订单分开输出。
- 如果整张图不是支付凭证（如聊天截图/资产余额/网页），输出 []。

图片路径：{path}"""


def _shrink_for_llm(image_path: str) -> str:
    """>600KB 的大图先压成长边1600px的JPEG副本再喂LLM，原图原样留档不动（人工复核看原图）。
    2026-07-20踩坑：1.2MB全屏长图识别3分07秒，超180s上限稳定失败；压图是治本。
    压缩失败退回原图——宁可慢，不可丢。"""
    src = Path(image_path).resolve()
    if src.stat().st_size <= 600 * 1024:
        return str(src)
    dst = src.with_name(src.stem + "_llm.jpg")
    try:
        import subprocess
        subprocess.run(
            ["sips", "-Z", "1600", "-s", "format", "jpeg", "-s", "formatOptions", "80",
             str(src), "--out", str(dst)],
            capture_output=True, timeout=30, check=True)
        return str(dst)
    except Exception:
        return str(src)


def recognize(image_path: str, note: str = "") -> list[dict]:
    """LLM 读图 → 结构化 list[dict]（一图可含多笔订单）。解析失败抛异常，由调用方走失败回执。
    必须传绝对路径——claude -p 子进程按自身 cwd 解析相对路径，会找不到图而挂住。"""
    prompt = RECOGNIZE_PROMPT.format(taxonomy=TAXONOMY, path=_shrink_for_llm(image_path))
    if note:
        prompt += (f"\n\n用户随手备注（判断分类/子类时优先参考）：{note}"
                   f"\n注意：备注会单独入档，「商品描述」字段只填截图里出现的商品信息，"
                   f"不要复述或改写备注；截图没有商品信息就留空串。")
    raw = _claude(prompt, timeout=300)  # 兜底放宽：压图失败退回原图时，大图仍需~3分钟
    m = re.search(r"\[.*\]", raw, re.S) or re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise ValueError(f"LLM 未返回 JSON: {raw[:120]}")
    data = json.loads(m.group())
    if isinstance(data, dict):  # 兼容旧格式：单对象也接受
        data = [data]
    return [r for r in data if isinstance(r, dict)]


def _tx_time_ms(rec: dict) -> int:
    """交易时间：截图里有完整时间用截图的；否则用当下（速记发生在支付当下，误差极小）。"""
    t = rec.get("交易时间")
    if t and isinstance(t, str) and t.lower() != "null":
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                return to_ms(t, fmt)
            except ValueError:
                continue
    return int(time.time() * 1000)


def _log_capture(conn, image_path: str, status: str, rec: dict | None,
                 bitable_id: str = "") -> None:
    r = rec or {}
    conn.execute(
        "INSERT INTO quick_captures (image_path,status,bitable_id,amount,merchant,detail) "
        "VALUES (?,?,?,?,?,?)",
        (image_path, status, bitable_id, r.get("金额"), r.get("商户名称"),
         json.dumps(r, ensure_ascii=False)))
    conn.commit()


def _receipt(text: str) -> None:
    """回执发户主A私聊（PRD 决策①：单笔进私聊，账单群只收周报）。失败只打印不阻断。"""
    try:
        from core.send_feishu_file import _token, send_msg
        chat = json.load(open(Path(__file__).parent.parent / "config" / "intake-schema.json")
                         )["chats"]["receipt"]
        send_msg(_token(), chat, "text", {"text": text})
    except Exception as e:  # 回执失败不能丢速记本身
        print(f"⚠️ 回执发送失败: {e}")  # 保留此行：L3 探针盯 quick-capture.log 此关键词兜底
        try:  # L2 即时兜底：私聊通道挂了降级独立群 webhook，别再静默 3 天
            from core.feishu_auth import alert
            alert(text)
        except Exception as e2:
            print(f"⚠️ 兜底告警也失败: {e2}")


def _handle_one(conn, rec: dict, image_path: str, owner: str, note: str) -> dict:
    """单笔记录的判重+入库（不含飞书 push，由 process 统一推）。返回 status/fk/展示要素。"""
    direction = rec.get("收支方向") or "支出"
    amt = abs(float(rec["金额"]))
    amt_signed = -amt if direction == "支出" else amt
    merchant = (rec.get("商户名称") or "未知商户").strip()
    ts = _tx_time_ms(rec)
    fk = f"{round(amt_signed, 2)}|{merchant}|{ts // 60000}"
    out = {"rec": rec, "fk": fk, "amt": amt, "merchant": merchant,
           "cat": rec.get("分类") or "其他",
           "sub": "-" + rec["子类"] if rec.get("子类") else "",
           "conf_note": "" if rec.get("置信") == "高" else f"\n置信{rec.get('置信','?')}，请扫一眼",
           "dup_note": ""}

    # 防重①：同 fuzzy_key（同分钟同额同商户）= 同一笔重发。带备注则把备注补进原记录
    #（即：先敲两下极速记，事后想补备注→敲三下对同一截图再发一次）
    dup = conn.execute(
        "SELECT id,商品描述,bitable_id FROM transactions WHERE fuzzy_key=?", (fk,)).fetchone()
    if dup:
        if note and note not in (dup["商品描述"] or ""):
            new_desc = " ".join(x for x in (dup["商品描述"], note) if x).strip()
            conn.execute("UPDATE transactions SET 商品描述=? WHERE id=?", (new_desc, dup["id"]))
            conn.commit()
            if dup["bitable_id"]:
                try:
                    from core.lark_sync import batch_update_fields
                    batch_update_fields([{"record_id": dup["bitable_id"],
                                          "fields": {"商品描述": new_desc}}])
                except Exception as e:
                    print(f"⚠️ 备注补写飞书失败: {e}")
            _log_capture(conn, image_path, "补备注", rec)
            return {**out, "status": "补备注"}
        _log_capture(conn, image_path, "重复忽略", rec)
        return {**out, "status": "重复忽略"}

    # 防重②：当天同额同商户已有记录 → 仍入库但回执提醒（可能真是两笔）
    day_dup = conn.execute(
        "SELECT 1 FROM transactions WHERE round(金额,2)=? AND 商户名称=? "
        "AND date(交易时间/1000,'unixepoch','localtime')=date(?/1000,'unixepoch','localtime')",
        (round(amt_signed, 2), merchant, ts)).fetchone()
    if day_dup:
        out["dup_note"] = "\n⚠️ 今天已有同额同商户记录，若是误触说一声"

    llm_desc = (rec.get("商品描述") or "").strip()
    # LLM 常把备注抄进商品描述，拼接前去重，避免"请淇淇弟吃火锅 请淇淇弟吃火锅"
    desc = llm_desc if note and note in llm_desc else " ".join(x for x in (note, llm_desc) if x).strip()
    conn.execute(
        "INSERT INTO transactions (交易时间,商户名称,商品描述,金额,币种,分类,子类,支付方式,"
        "收支方向,交易状态,交易单号,数据来源,账单归属方,fuzzy_key) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (ts, merchant, desc, amt_signed, "CNY",
         out["cat"], rec.get("子类") or "", rec.get("支付渠道") or "",
         direction, "速记", "", "截图速记", owner, fk))
    conn.commit()
    return {**out, "status": "已入库"}


def process(image_path: str, owner: str = "户主A", db_path: str | None = None,
            receipt: bool = True, note: str = "") -> dict:
    """完整处理一张截图（可含多笔订单，逐笔入库）。返回结果 dict，server 与 CLI 共用。
    note=用户敲三下时随手补的备注（影响分类判断，并存进商品描述）。"""
    db_path = db_path or cfg()["paths"]["db"]
    conn = connect(db_path)
    say = _receipt if receipt else (lambda t: print(f"[回执略] {t}"))

    try:
        recs = recognize(image_path, note=note)
    except Exception as e:
        _log_capture(conn, image_path, "识别失败", None)
        say(f"⚠️ 速记失败 · 识别出错({e})\n图已存 {Path(image_path).name}，稍后主会话处理")
        return {"status": "识别失败", "error": str(e)}

    valid = [r for r in recs if r.get("是否支付凭证") and r.get("金额")]
    if not valid:
        first = recs[0] if recs else None
        _log_capture(conn, image_path, "识别失败", first)
        say(f"⚠️ 速记未入库 · 没认出支付信息（{(first or {}).get('商户名称') or '非支付凭证'}）\n"
            f"图已存 {Path(image_path).name}")
        return {"status": "识别失败", "rec": first}

    results = [_handle_one(conn, r, image_path, owner, note) for r in valid]
    inserted = [r for r in results if r["status"] == "已入库"]

    # 写回飞书主库（复用增量 push：bitable_id 为空的行会被推上去并回填 record_id）
    sync_note = ""
    if inserted:
        try:
            from core import lark_sync
            lark_sync.push()
        except Exception as e:
            sync_note = f"（飞书同步失败:{e}，本地已记，稍后自动补推）"
        for r in inserted:
            row = conn.execute("SELECT bitable_id FROM transactions WHERE fuzzy_key=?",
                               (r["fk"],)).fetchone()
            r["bitable_id"] = row["bitable_id"] if row else ""
            _log_capture(conn, image_path, "已入库", r["rec"], r["bitable_id"])

    if len(results) == 1:  # 单笔：保持原有回执格式（首行=金额+分类，手机横幅只露第一行）
        r = results[0]
        if r["status"] == "补备注":
            say(f"📝 已补备注到原记录：¥{r['amt']:.2f} {r['merchant']}\n「{note}」")
        elif r["status"] == "重复忽略":
            say(f"🔁 重复触发：¥{r['amt']:.2f} {r['merchant']} 已记过，本次忽略")
        else:
            say(f"📸 ¥{r['amt']:.2f} · {r['cat']}{r['sub']}\n"
                f"{r['merchant']}{'｜' + note if note else ''}{r['conf_note']}{sync_note}{r['dup_note']}")
    else:  # 多笔：一条回执逐行列出（先用后付等订单列表截图会走到这里）
        icon = {"已入库": "📸", "补备注": "📝", "重复忽略": "🔁"}
        total = sum(r["amt"] for r in inserted)
        lines = [f"{icon[r['status']]} ¥{r['amt']:.2f} · {r['cat']}{r['sub']}｜{r['merchant']}"
                 f"{r['conf_note']}{r['dup_note']}" for r in results]
        say(f"📸 本图识别到 {len(results)} 笔，入库 {len(inserted)} 笔 合计¥{total:.2f}"
            f"{'｜' + note if note else ''}{sync_note}\n" + "\n".join(lines))

    status = "已入库" if inserted else results[0]["status"]
    return {"status": status, "rec": valid[0], "records": results,
            "bitable_id": (inserted[0].get("bitable_id", "") if inserted else "")}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--owner", default="户主A")
    ap.add_argument("--db", default=None)
    ap.add_argument("--no-receipt", action="store_true")
    a = ap.parse_args()
    res = process(a.image, owner=a.owner, db_path=a.db, receipt=not a.no_receipt)
    print(json.dumps({k: v for k, v in res.items() if k != "rec"}, ensure_ascii=False))

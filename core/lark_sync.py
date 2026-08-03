"""
飞书 Bitable 同步：主库(飞书) ↔ 本地镜像(finance.db)。

飞书 Bitable 是主库（协作录入 + 手机查看），本地是镜像（快查 + 分析 + PWA）。
- pull：把 Bitable 全量拉到本地（初始化镜像 / 日常刷新）。
- push：把本地新解析、Bitable 尚无的记录写回主库（去重后增量）。

字段：Bitable 金额存正数字符串，靠收支方向定符号；本地统一支出为负。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import requests
import yaml

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.models import connect, parse_amount

BASE = "https://open.feishu.cn/open-apis"


def _cfg() -> dict:
    return yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))


def get_token(cfg) -> str:
    l = cfg["lark"]
    r = requests.post(
        f"{BASE}/auth/v3/tenant_access_token/internal",
        json={"app_id": l["app_id"], "app_secret": l["app_secret"]},
        timeout=30,
    )
    r.raise_for_status()
    d = r.json()
    if d.get("code") != 0:
        raise RuntimeError(f"飞书鉴权失败: {d.get('msg')}")
    return d["tenant_access_token"]


def fetch_all(cfg, token: str) -> list[dict]:
    """分页拉取 Bitable 全部记录，返回 record 列表。"""
    l = cfg["lark"]
    url = f"{BASE}/bitable/v1/apps/{l['app_token']}/tables/{l['table_id']}/records"
    headers = {"Authorization": f"Bearer {token}"}
    items, page_token = [], None
    while True:
        params = {"page_size": 500}
        if page_token:
            params["page_token"] = page_token
        r = requests.get(url, headers=headers, params=params, timeout=60)
        r.raise_for_status()
        d = r.json()
        if d.get("code") != 0:
            raise RuntimeError(f"拉取失败: {d.get('msg')}")
        data = d["data"]
        items.extend(data.get("items", []))
        if not data.get("has_more"):
            break
        page_token = data.get("page_token")
    return items


def _s(v) -> str:
    """Bitable 字段值 → 字符串（None→空，富文本数组取 text）。"""
    if v is None:
        return ""
    if isinstance(v, list):
        return "".join(x.get("text", "") if isinstance(x, dict) else str(x) for x in v)
    return str(v)


import re as _re
_BANK_PREFIXES = ["跨行消费", "跨行二维码支付", "跨行无卡消费", "网银在线", "美团支付",
                  "抖音支付", "财付通", "快捷支付", "云闪付消费", "银联在线", "手机支付"]


def _norm_merchant(name: str) -> str:
    s = (name or "").strip()
    for p in _BANK_PREFIXES:
        if s.startswith(p):
            s = s[len(p):].lstrip("，,、 ")
    return s.strip()


def dedup_bank_rows(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """去高置信同源重复(同日+同额+同商户，且金额带精确小数或带渠道前缀变体)。
    保守保留整元金额的同名重复(可能是两趟公交/两次真消费)。返回 (保留, 去掉)。"""
    groups: dict = {}
    for r in rows:
        if r["收支方向"] != "支出":
            continue
        day = (r["交易时间"] + 8 * 3600 * 1000) // 86400000  # CST 日
        groups.setdefault((day, round(r["金额"], 2), _norm_merchant(r["商户名称"])), []).append(r)

    drop_ids = set()
    removed = []
    for (day, amt, merch), recs in groups.items():
        if len(recs) < 2:
            continue
        precise = round(abs(amt) * 100) % 100 != 0
        prefix_variant = len({rr["商户名称"] for rr in recs}) > 1
        if precise or prefix_variant:  # 高置信：保留第一条，其余去掉
            for rr in recs[1:]:
                drop_ids.add(id(rr))
                removed.append(rr)
    kept = [r for r in rows if id(r) not in drop_ids]
    return kept, removed


def infer_source(source: str, pay_method: str) -> str:
    """数据来源为空时(银行账单直刷,导入未打标)，按支付方式回填来源标签。
    只在 source 为空时生效——微信/支付宝记录已有来源，不会被覆盖。"""
    if source:
        return source
    p = pay_method or ""
    if "招商" in p or "招行" in p:
        return "招行账单"
    if "汇丰" in p or "Pulse" in p:
        return "汇丰账单"
    if "兴业" in p:
        return "兴业账单"
    if "农业" in p or "农行" in p:
        return "农行账单"
    return source


def fetch_select_maps(cfg, token: str) -> dict:
    """取所有单选字段的 option_id→文本 映射，用于翻译历史脏数据(openclaw 误写 option_id)。"""
    l = cfg["lark"]
    url = f"{BASE}/bitable/v1/apps/{l['app_token']}/tables/{l['table_id']}/fields"
    r = requests.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=30)
    r.raise_for_status()
    maps = {}
    for fld in r.json()["data"]["items"]:
        if fld["type"] == 3:  # 单选
            opts = (fld.get("property") or {}).get("options") or []
            maps[fld["field_name"]] = {o["id"]: o["name"] for o in opts}
    return maps


def _sel(v, field: str, maps: dict) -> str:
    """单选字段取值：若是 option_id 则翻译成文本，否则原样返回。"""
    s = _s(v)
    return maps.get(field, {}).get(s, s)


def record_to_row(rec: dict, maps: dict | None = None) -> dict | None:
    """Bitable record → 本地 transactions 行 dict。无效记录返回 None。"""
    maps = maps or {}
    f = rec.get("fields", {})
    t = f.get("交易时间")
    if not t:
        return None
    # 已吸收的速记（见 core/quick_absorb.py）：主库留审计，镜像不进——分析口径自动干净
    if _sel(f.get("交易状态"), "交易状态", maps) == "已吸收":
        return None
    direction = _sel(f.get("收支方向"), "收支方向", maps)
    amt = parse_amount(_s(f.get("金额")) or "0", direction)
    merchant = _s(f.get("商户名称"))
    pay = _s(f.get("支付方式"))
    minute = int(t) // 60000
    return {
        "交易时间": int(t),
        "商户名称": merchant,
        "商品描述": _s(f.get("商品描述")),
        "金额": amt,
        "币种": _s(f.get("币种")) or "CNY",
        "分类": _sel(f.get("分类"), "分类", maps),
        "子类": _s(f.get("子类")),
        "支付方式": pay,
        "收支方向": direction,
        "交易状态": _sel(f.get("交易状态"), "交易状态", maps),
        "交易单号": _s(f.get("交易单号")),
        "数据来源": infer_source(_sel(f.get("数据来源"), "数据来源", maps), pay),
        "账单归属方": _s(f.get("账单归属方")),
        "fuzzy_key": f"{round(amt,2)}|{merchant}|{minute}",
        "bitable_id": rec.get("record_id", ""),
    }


def pull(replace: bool = True) -> int:
    """拉取 Bitable 全量到本地。replace=True 时重建镜像（清空本地后全量写入）。"""
    cfg = _cfg()
    token = get_token(cfg)
    maps = fetch_select_maps(cfg, token)  # 单选 option_id→文本，修历史脏数据
    records = fetch_all(cfg, token)
    rows = [r for r in (record_to_row(x, maps) for x in records) if r]

    rows, removed = dedup_bank_rows(rows)  # 去高置信同源重复(本地镜像层)
    if removed:
        impact = sum(-r["金额"] for r in removed)
        print(f"  ↳ 去重：移除 {len(removed)} 条高置信重复，消费校正 −¥{impact:,.2f}")

    conn = connect(cfg["paths"]["db"])
    if replace:
        conn.execute("DELETE FROM transactions")
    cols = list(rows[0].keys())
    conn.executemany(
        f"INSERT INTO transactions ({','.join(cols)}) VALUES ({','.join('?'*len(cols))})",
        [[r[c] for c in cols] for r in rows],
    )
    conn.commit()
    return len(rows)


def _row_to_fields(r) -> dict:
    """本地 transactions 行 → Bitable fields。金额转回正数字符串（主库口径）。"""
    return {
        "交易时间": int(r["交易时间"]),
        "商户名称": r["商户名称"] or "",
        "商品描述": r["商品描述"] or "",
        "金额": abs(r["金额"]),  # 飞书「金额」是数字字段，传 float（非字符串）
        "币种": r["币种"] or "CNY",
        "分类": r["分类"] or "",
        "子类": r["子类"] or "",  # 漏推子类会在下次全量 pull 时把本地子类冲空（2026-07-19踩坑）
        "支付方式": r["支付方式"] or "",
        "收支方向": r["收支方向"] or "",
        "交易状态": r["交易状态"] or "",
        "交易单号": r["交易单号"] or "",
        "数据来源": r["数据来源"] or "",
        "账单归属方": r["账单归属方"] or "",
    }


def push(dry_run: bool = False) -> dict:
    """
    把本地「飞书还没有的」记录写回主库。
    判定：bitable_id 为空 = 本地解析、未上传。再按交易单号对已镜像记录去重，避免重复写。
    成功后回填 record_id 到本地（下次不再重复推）。
    """
    cfg = _cfg()
    conn = connect(cfg["paths"]["db"])

    pending = conn.execute(
        "SELECT * FROM transactions WHERE bitable_id IS NULL OR bitable_id=''"
    ).fetchall()
    seen = {row[0] for row in conn.execute(
        "SELECT 交易单号 FROM transactions WHERE bitable_id!='' AND 交易单号!=''")}
    to_push = [r for r in pending if not (r["交易单号"] and r["交易单号"] in seen)]

    if dry_run:
        return {"pending": len(pending), "to_push": len(to_push),
                "skipped_dup": len(pending) - len(to_push)}

    if not to_push:
        return {"pending": len(pending), "to_push": 0, "created": 0}

    token = get_token(cfg)
    url = f"{BASE}/bitable/v1/apps/{cfg['lark']['app_token']}/tables/{cfg['lark']['table_id']}/records/batch_create"
    headers = {"Authorization": f"Bearer {token}"}
    created = 0
    for i in range(0, len(to_push), 100):  # 飞书 batch_create 单次上限 100
        batch = to_push[i:i + 100]
        resp = requests.post(url, headers=headers,
                             json={"records": [{"fields": _row_to_fields(r)} for r in batch]},
                             timeout=60)
        resp.raise_for_status()
        d = resp.json()
        if d.get("code") != 0:
            raise RuntimeError(f"batch_create 失败: {d.get('msg')}")
        for r, made in zip(batch, d["data"]["records"]):
            conn.execute("UPDATE transactions SET bitable_id=? WHERE id=?",
                         (made["record_id"], r["id"]))
        created += len(batch)
    conn.commit()
    return {"pending": len(pending), "to_push": len(to_push), "created": created}


def delete_records(record_ids: list[str]) -> int:
    """删除飞书记录（验证/清理用）。返回删除数。"""
    cfg = _cfg()
    token = get_token(cfg)
    url = f"{BASE}/bitable/v1/apps/{cfg['lark']['app_token']}/tables/{cfg['lark']['table_id']}/records/batch_delete"
    resp = requests.post(url, headers={"Authorization": f"Bearer {token}"},
                         json={"records": record_ids}, timeout=60)
    resp.raise_for_status()
    return len(record_ids) if resp.json().get("code") == 0 else 0


def batch_update_fields(updates: list[dict]) -> int:
    """
    批量更新已存在记录的字段（用于写回精细分类等）。
    updates: [{"record_id": "rec...", "fields": {"分类": "...", "子类": "..."}}, ...]
    ⚠️ 铁律#5：不要 PUT 字段定义。直接 batch_update 记录——单选字段写入新值会
    自动新增选项、不孤立已有记录。返回成功更新数。
    """
    if not updates:
        return 0
    cfg = _cfg()
    token = get_token(cfg)
    url = f"{BASE}/bitable/v1/apps/{cfg['lark']['app_token']}/tables/{cfg['lark']['table_id']}/records/batch_update"
    headers = {"Authorization": f"Bearer {token}"}
    done = 0
    for i in range(0, len(updates), 100):  # 飞书 batch_update 单次上限 100
        batch = updates[i:i + 100]
        resp = requests.post(url, headers=headers,
                             json={"records": [{"record_id": u["record_id"], "fields": u["fields"]} for u in batch]},
                             timeout=60)
        resp.raise_for_status()
        d = resp.json()
        if d.get("code") != 0:
            raise RuntimeError(f"batch_update 失败: {d.get('msg')}")
        done += len(batch)
    return done


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["pull", "push"], default="pull", nargs="?")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if args.cmd == "pull":
        n = pull(replace=True)
        print(f"✅ 从飞书 Bitable 拉取 {n} 条 → 本地镜像")
        conn = connect(_cfg()["paths"]["db"])
        print("\n═══ 本地镜像按月分布 ═══")
        for r in conn.execute("""
            SELECT strftime('%Y-%m', 交易时间/1000,'unixepoch','localtime') m,
                   COUNT(*) c, ROUND(SUM(CASE WHEN 收支方向='支出' THEN -金额 ELSE 0 END),0) 支出
            FROM transactions GROUP BY m ORDER BY m
        """):
            print(f"  {r['m']}  {r['c']:>3}条  支出¥{r['支出']:>9,.0f}")
    else:
        res = push(dry_run=args.dry_run)
        print(("[dry-run] " if args.dry_run else "✅ push ") + str(res))

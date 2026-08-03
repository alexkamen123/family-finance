#!/usr/bin/env python3
"""
账单导入主管线：解析 → 去重 → 入库（本地 SQLite）。

用法：
    python import_bills.py <文件...> --owner 户主A [--db data/finance.db] [--dry-run]

按文件名 / 扩展名自动路由到对应解析器：
    含「支付宝」或 .csv  → 支付宝解析器
    含「微信」或 .xlsx  → 微信解析器

--dry-run：只解析+去重+打印统计，不写库（验证阶段用）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 让 core / parsers 可被导入（脚本从项目根运行）
sys.path.insert(0, str(Path(__file__).parent))

from core.models import connect, Transaction
from core.dedup import dedup, fingerprint_report
from parsers import alipay, wechat


def route(path: Path):
    """根据文件名/扩展名选择解析器。"""
    name = path.name
    if "支付宝" in name or path.suffix.lower() == ".csv":
        return alipay
    if "微信" in name or path.suffix.lower() in (".xlsx", ".xls"):
        return wechat
    raise ValueError(f"无法识别账单来源：{name}")


def insert(conn, records: list[Transaction]) -> tuple[int, int]:
    """写库，带库级防重：有单号查单号、无单号查 fuzzy_key，库里已有则跳过。

    批内去重由 dedup() 负责；这里防的是「与库中已有数据」撞车——
    transactions 历史上无唯一约束，重复导入同一份账单会直接翻倍记账。
    返回 (写入条数, 跳过条数)。
    """
    cols = ["交易时间", "商户名称", "商品描述", "金额", "币种", "分类",
            "支付方式", "收支方向", "交易状态", "交易单号", "数据来源", "账单归属方", "fuzzy_key"]
    placeholders = ",".join("?" * len(cols))
    sql = f"INSERT INTO transactions ({','.join(cols)}) VALUES ({placeholders})"
    inserted = skipped = 0
    for r in records:
        amt, merchant, minute = r.fuzzy_key()
        fk = f"{amt}|{merchant}|{minute}"
        danhao = (r.交易单号 or "").strip()
        if danhao:
            dup = conn.execute(
                "SELECT 1 FROM transactions WHERE 交易单号=? LIMIT 1", (danhao,)).fetchone()
        else:
            dup = conn.execute(
                "SELECT 1 FROM transactions WHERE fuzzy_key=? LIMIT 1", (fk,)).fetchone()
        if dup:
            skipped += 1
            continue
        conn.execute(sql, [
            r.交易时间, r.商户名称, r.商品描述, r.金额, r.币种, r.分类,
            r.支付方式, r.收支方向, r.交易状态, r.交易单号, r.数据来源, r.账单归属方, fk,
        ])
        inserted += 1
    conn.commit()
    return inserted, skipped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+", help="账单文件路径")
    ap.add_argument("--owner", required=True, help="账单归属方，如 户主A")
    ap.add_argument("--db", default="data/finance.db")
    ap.add_argument("--dry-run", action="store_true", help="只验证不写库")
    ap.add_argument("--window", type=int, default=2, help="模糊去重时间容差(分钟)")
    args = ap.parse_args()

    all_records: list[Transaction] = []
    for f in args.files:
        p = Path(f)
        mod = route(p)
        recs = mod.parse(p, args.owner)
        print(f"📄 {p.name}  →  {mod.__name__.split('.')[-1]}  解析 {len(recs)} 条")
        all_records.extend(recs)

    kept, removed = dedup(all_records, window_minutes=args.window)
    print(f"\n合计解析 {len(all_records)} 条 → 去重后 {len(kept)} 条")
    print(fingerprint_report(removed))

    expense = sum(-r.金额 for r in kept if r.收支方向 == "支出")
    income = sum(r.金额 for r in kept if r.收支方向 == "收入")
    print(f"\n💰 支出合计 ¥{expense:,.2f}  |  收入合计 ¥{income:,.2f}  |  净 ¥{income-expense:,.2f}")

    if args.dry_run:
        print("\n(dry-run，未写库)")
        return

    Path(args.db).parent.mkdir(parents=True, exist_ok=True)
    conn = connect(args.db)
    inserted, skipped = insert(conn, kept)
    tail = f"，跳过 {skipped} 条库中已存在的重复）" if skipped else "）"
    print(f"\n✅ 已写入 {args.db}（新增 {inserted} 条{tail}")

    # 速记吸收：正式账单到了，替换同笔的截图速记（离线/失败不阻断导入本身）
    try:
        from core.quick_absorb import absorb
        r = absorb(db_path=args.db)
        if r["absorbed"] or r["ambiguous"]:
            print(f"🔄 吸收速记 {r['absorbed']} 笔" +
                  (f"，{len(r['ambiguous'])} 笔多候选待人工核对" if r["ambiguous"] else ""))
    except Exception as e:
        print(f"⚠️ 速记吸收跳过（{e}），可稍后手动跑 python core/quick_absorb.py")


if __name__ == "__main__":
    main()

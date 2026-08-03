"""
数据模型：标准交易记录 + 本地 SQLite 三表（finance.db）。

设计原则
- 标准记录字段与现有飞书 Bitable 完全对齐，迁移零摩擦。
- 本地 SQLite 是「镜像 + 快查 + 离线分析」层，飞书 Bitable 仍是主库（协作录入 / 手机查看）。
- snapshots 表直接接管旧的 family_assets.db 结构，把资产线数据续上。
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, asdict, field
from datetime import datetime
from pathlib import Path
from typing import Optional

# ── 标准字段（与飞书 Bitable 列名一一对应）────────────────────────────
# 交易时间,商户名称,商品描述,金额,币种,分类,支付方式,收支方向,交易状态,交易单号,数据来源,账单归属方


@dataclass
class Transaction:
    """一条标准化后的流水。金额：支出为负、收入为正（与现有 Bitable 约定一致）。"""
    交易时间: int            # 毫秒时间戳
    商户名称: str
    金额: float
    收支方向: str            # 支出 / 收入
    数据来源: str            # 支付宝 / 微信支付 / 云闪付
    账单归属方: str           # 户主A / 户主B（必填，导入时指定）
    商品描述: str = ""
    币种: str = "CNY"
    分类: str = ""
    支付方式: str = ""
    交易状态: str = ""
    交易单号: str = ""

    def dedup_key(self) -> str:
        """精确去重主键：有交易单号用单号；无单号（如云闪付图片）留空，交给模糊去重。"""
        return (self.交易单号 or "").strip()

    def fuzzy_key(self) -> tuple:
        """模糊去重指纹：时间(分钟级) + 金额 + 商户。用于无单号或跨平台重复。"""
        minute = self.交易时间 // 60000  # 毫秒 → 分钟
        return (round(self.金额, 2), self.商户名称.strip(), minute)

    def as_dict(self) -> dict:
        return asdict(self)


# ── 工具：时间戳转换 ──────────────────────────────────────────────────
def to_ms(ts: str, fmt: str = "%Y-%m-%d %H:%M:%S") -> int:
    """字符串时间 → 毫秒时间戳。"""
    return int(datetime.strptime(ts.strip(), fmt).timestamp() * 1000)


def parse_amount(raw: str | float, direction: str) -> float:
    """金额标准化：去掉 ¥/¥/空格，支出取负、收入取正。"""
    if isinstance(raw, str):
        raw = raw.replace("¥", "").replace("￥", "").replace(",", "").strip()
    amt = abs(float(raw or 0))
    return -amt if direction == "支出" else amt


# ── SQLite schema ────────────────────────────────────────────────────
SCHEMA = """
CREATE TABLE IF NOT EXISTS transactions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    交易时间       INTEGER NOT NULL,      -- 毫秒时间戳
    商户名称       TEXT NOT NULL,
    商品描述       TEXT DEFAULT '',
    金额          REAL NOT NULL,          -- 支出负、收入正
    币种          TEXT DEFAULT 'CNY',
    分类          TEXT DEFAULT '',
    子类          TEXT DEFAULT '',
    支付方式       TEXT DEFAULT '',
    收支方向       TEXT,
    交易状态       TEXT DEFAULT '',
    交易单号       TEXT DEFAULT '',
    数据来源       TEXT,
    账单归属方      TEXT,
    fuzzy_key     TEXT,                   -- 模糊去重指纹（金额|商户|分钟）
    bitable_id    TEXT DEFAULT '',        -- 飞书 Bitable record_id，同步用
    created_at    TEXT DEFAULT (datetime('now','localtime'))
);
-- 唯一部分索引：非空单号数据库级防重；空单号(截图/手工)不受限，靠 fuzzy_key 兜底
DROP INDEX IF EXISTS idx_tx_danhao;
CREATE UNIQUE INDEX IF NOT EXISTS uidx_tx_danhao
    ON transactions(交易单号) WHERE 交易单号 IS NOT NULL AND 交易单号 != '';
CREATE INDEX IF NOT EXISTS idx_tx_fuzzy  ON transactions(fuzzy_key);
CREATE INDEX IF NOT EXISTS idx_tx_time   ON transactions(交易时间);

-- 资产快照：接管旧 family_assets.db 的 snapshots 表结构，原样续上
CREATE TABLE IF NOT EXISTS snapshots (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    date                TEXT NOT NULL,     -- 盘点日期 YYYY-MM-DD
    total_assets_cny    REAL,
    total_debt_cny      REAL,
    stock_risk_cny      REAL,              -- 风险投资-股票
    stable_invest_cny   REAL,              -- 稳健理财
    domestic_cash_cny   REAL,              -- 境内灵活取用
    hk_locked_cny       REAL,              -- 境外不能动
    hk_ammo_cny         REAL,              -- 境外弹药
    monthly_income_cny  REAL,
    monthly_expense_cny REAL,
    notes               TEXT,
    created_at          TEXT DEFAULT (datetime('now','localtime'))
);

-- 告警/规则引擎：把 V1.1 资产方案里的硬规则代码化
CREATE TABLE IF NOT EXISTS alerts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    rule        TEXT NOT NULL,             -- 规则标识，如 hsbc_threshold
    level       TEXT,                      -- info / warn / danger
    message     TEXT,
    fired_at    TEXT DEFAULT (datetime('now','localtime')),
    resolved    INTEGER DEFAULT 0
);

-- 收入台账：工资走银行代发，不在账单流水里，单独按月按人记实发
CREATE TABLE IF NOT EXISTS income (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    month       TEXT NOT NULL,             -- YYYY-MM
    person      TEXT NOT NULL,
    net_cny     REAL NOT NULL,             -- 银行实发(到手)
    gross_cny   REAL,                      -- 应发
    notes       TEXT,
    created_at  TEXT DEFAULT (datetime('now','localtime')),
    UNIQUE(month, person)
);

-- 速记台账：敲背截图速记的审计留痕。transactions 本地 id 会随 pull 重建漂移，
-- 稳定引用用 bitable_id；被月度账单吸收后 status='已吸收'（Bitable 侧同步打标）
CREATE TABLE IF NOT EXISTS quick_captures (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    captured_at TEXT DEFAULT (datetime('now','localtime')),
    image_path  TEXT,
    status      TEXT,                      -- 已入库/重复忽略/识别失败/已吸收
    bitable_id  TEXT DEFAULT '',
    amount      REAL,
    merchant    TEXT,
    detail      TEXT                       -- 识别原始JSON/吸收信息
);

-- 大额事件台账：不在账单里的大额(月子/月嫂/大额转账，常由户主B经手)，对账纳入
CREATE TABLE IF NOT EXISTS large_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    date        TEXT NOT NULL,             -- YYYY-MM-DD
    amount_cny  REAL NOT NULL,             -- 正数
    direction   TEXT DEFAULT '支出',        -- 支出/收入/转账
    payer       TEXT,                      -- 户主A/户主B
    category    TEXT,                      -- 月子/月嫂/育儿/大额转账...
    notes       TEXT,
    is_estimate INTEGER DEFAULT 0,         -- 1=粗估待核实
    created_at  TEXT DEFAULT (datetime('now','localtime'))
);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    """打开（必要时创建）finance.db，确保 schema 就绪。"""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


if __name__ == "__main__":
    # 自检：建库 + 打印表结构
    import sys
    db = sys.argv[1] if len(sys.argv) > 1 else "data/finance.db"
    Path(db).parent.mkdir(parents=True, exist_ok=True)
    c = connect(db)
    tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    print(f"✅ finance.db 就绪：{db}")
    print(f"   表：{', '.join(tables)}")

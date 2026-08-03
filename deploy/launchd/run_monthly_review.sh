#!/bin/bash
# 月初自动月度复盘：跑 monthly_review（自动取最新有数据月）+ reconcile（最近两快照），
# 两者结尾都会向 data/evolution_log.csv append 自进化指标。仅本地 SQLite，无写飞书/无动钱。
# 由 com.kazi.family-finance-monthly-review.plist 在每月 1 号触发。
set -uo pipefail

REPO="$HOME/Projects/family-finance"
PY="$HOME/opt/anaconda3/bin/python3"
LOG="/tmp/family-finance-monthly-review.log"

echo "═══ $(date '+%Y-%m-%d %H:%M:%S') 月初自动月度复盘 ═══" >>"$LOG"
cd "$REPO" || { echo "cd 失败：$REPO" >>"$LOG"; exit 1; }

# 1. 月度消费复盘（无参=最新有数据月），结尾 append 指标
"$PY" analysis/monthly_review.py >>"$LOG" 2>&1

# 2. 最近两个快照的对账（揪差异条数/净资产变化），结尾 append 指标
LAST_TWO=$("$PY" - <<'PYEOF'
import sqlite3, yaml, pathlib
root = pathlib.Path("$HOME/Projects/family-finance")
cfg = yaml.safe_load(open(root / "config.yaml"))
db = root / cfg["paths"]["db"]
c = sqlite3.connect(db)
ds = [r[0] for r in c.execute("SELECT date FROM snapshots ORDER BY date DESC LIMIT 2")]
print(f"{ds[1]} {ds[0]}" if len(ds) >= 2 else "")
PYEOF
)
if [ -n "$LAST_TWO" ]; then
  "$PY" analysis/reconcile.py $LAST_TWO >>"$LOG" 2>&1
else
  echo "快照不足两个，跳过对账" >>"$LOG"
fi

echo "═══ 完成 $(date '+%H:%M:%S') ═══" >>"$LOG"

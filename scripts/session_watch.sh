#!/usr/bin/env bash
# 财神会话自动重置巡检：transcript 超阈值 + 空闲时段 → 自动跑 reset_group_session.sh。
#
# 背景：账单群 chat→session 长驻不清，上下文滚雪球（健康约 640KB，出过事的 17MB），
# 会导致响应变慢、幻觉、卡死。此前靠人肉发现后手动 reset，本脚本把它自动化。
# 判据：transcript > MAX_MB 且 距最后活跃 > IDLE_MIN 分钟（避免打断进行中的群对话）。
#
# 由 launchd 每小时拉起：~/Library/LaunchAgents/ai.family-finance.session-watch.plist
set -euo pipefail

CHAT="oc_YOUR_CHAT_ID"   # 账单录入群
SESS="$HOME/.lark-channel/sessions.json"
# transcript 目录名 = 项目绝对路径把 / 换成 -（Claude Code 的编码规则），动态生成避免写死用户名
PROJ_DIR="${PROJ_DIR:-$HOME/Projects/family-finance}"
TRANS_DIR="$HOME/.claude-bridge/projects/$(printf '%s' "$PROJ_DIR" | tr '/' '-')"
LOG="$HOME/.lark-channel/logs/session_watch.log"
MAX_MB=5
IDLE_MIN=30
PY="$HOME/opt/anaconda3/bin/python3"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

[ -f "$SESS" ] || exit 0

read -r SID IDLE <<<"$("$PY" - "$SESS" "$CHAT" <<'PYEOF'
import json, sys, time
d = json.load(open(sys.argv[1])).get(sys.argv[2])
if not d:
    print("NONE 0")
else:
    idle_min = int((time.time() * 1000 - d.get("updatedAt", 0)) / 60000)
    print(d["sessionId"], idle_min)
PYEOF
)"

[ "$SID" = "NONE" ] && exit 0
F="$TRANS_DIR/$SID.jsonl"
if [ ! -f "$F" ]; then
  echo "$(date '+%F %T') OK: 会话 $SID 尚无 transcript（全新会话）" >> "$LOG"
  exit 0
fi

SIZE_MB=$(( $(stat -f%z "$F") / 1048576 ))
if [ "$SIZE_MB" -ge "$MAX_MB" ] && [ "$IDLE" -ge "$IDLE_MIN" ]; then
  echo "$(date '+%F %T') transcript ${SIZE_MB}MB>=${MAX_MB}MB 且空闲 ${IDLE}min，自动重置会话 $SID" >> "$LOG"
  bash "$ROOT/scripts/reset_group_session.sh" >> "$LOG" 2>&1
else
  echo "$(date '+%F %T') OK: ${SIZE_MB}MB / 空闲 ${IDLE}min（阈值 ${MAX_MB}MB & ${IDLE_MIN}min）" >> "$LOG"
fi

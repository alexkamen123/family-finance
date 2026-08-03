#!/usr/bin/env bash
# 一键重置账单群的 claude 会话（清掉臃肿/损坏的上下文，下条消息开全新会话）。
#
# 背景：lark-channel daemon 把 chat→session 映射存在**内存**里、按 message 持久化到
# sessions.json。光改磁盘文件会被覆盖，必须「停 daemon→清会话→起 daemon」才生效。
# 本脚本只动财神 bot(cli_YOUR_APP_ID)，不碰宝宝 bot。
#
# 何时用：群 bot 连续跑了几轮重分析后开始「一直 Thinking 不回」/ 工具调用反复失败，
#        多半是会话上下文撑爆。跑一下本脚本，再让群里重发需求即可。
#
# 用法：bash scripts/reset_group_session.sh
set -euo pipefail

CHAT="oc_YOUR_CHAT_ID"   # 账单录入群
PLIST="$HOME/Library/LaunchAgents/ai.lark-channel-bridge.bot.plist"
# bridge 0.5.x 起 sessions.json 在 profile 目录（旧版在 ~/.lark-channel/ 根）
SESS="$HOME/.lark-channel/profiles/finance/sessions.json"
PY="$HOME/opt/anaconda3/bin/python3"

echo "1/4 备份 sessions.json"
mkdir -p "$HOME/config-backups"
cp "$SESS" "$HOME/config-backups/sessions.json.bak.$(date +%Y%m%d_%H%M%S)"

echo "2/4 停财神 daemon（不碰宝宝 bot）"
launchctl unload "$PLIST"
sleep 1

echo "3/4 清账单群会话条目"
"$PY" - "$SESS" "$CHAT" <<'PYEOF'
import json, sys
f, chat = sys.argv[1], sys.argv[2]
d = json.load(open(f))
r = d.pop(chat, None)
json.dump(d, open(f, "w"), ensure_ascii=False, indent=2)
print("   移除:", r["sessionId"] if r else "(本就没有)")
PYEOF

echo "4/4 重起财神 daemon"
launchctl load "$PLIST"
sleep 3
if pgrep -f "lark-channel-bridge run" | grep -vq "$(pgrep -f baby 2>/dev/null || echo NONE)"; then
  echo "✅ 财神已重起，账单群会话已清空。去群里重发需求即可（会开全新会话）。"
else
  echo "⚠️ 财神 daemon 没起来，检查：launchctl list | grep lark"
fi

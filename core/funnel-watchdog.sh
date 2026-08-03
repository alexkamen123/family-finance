#!/bin/bash
# Funnel 看门狗（2026-07-20 起）：每 10 分钟经代理出口探测公网 Funnel 通路，
# 连续 2 次失败 → 自动重启 ai.tailscaled-userspace（自愈）→ 复测 → 独立 webhook 告警。
# 起因：7/19-20 tailscaled 控制面经代理断连后 Funnel 边缘会话卡死数小时，
#       周报链接与速记上传同时 TLS 失败，重启 tailscaled 即恢复——故上自愈。
# 兼职周报自检：周日 21:15 后若 work/last_weekly_sent.txt 不是当周 → 红卡告警。
# 告警走 bridge-delivery-probe 同款独立 incoming webhook（不依赖 bot websocket）。
set -u
ROOT="$HOME/Projects/family-finance"
STATE="$ROOT/work/funnel-watchdog.state"
LOG="/tmp/funnel-watchdog.log"
URL="https://192.tail1e9def.ts.net/health"
PROXY="http://127.0.0.1:8118"
RECONNECT="$HOME/.claude/scripts/claude-update-reconnect.sh"
WEBHOOK=$(grep -m1 '^FEISHU_WEBHOOK=' "$RECONNECT" 2>/dev/null | cut -d'"' -f2)
SECRET=$(grep -m1 '^FEISHU_SECRET=' "$RECONNECT" 2>/dev/null | cut -d'"' -f2)

log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }
get() { grep -m1 "^$1=" "$STATE" 2>/dev/null | cut -d= -f2; }
set_kv() {
  local tmp="$STATE.tmp"
  { grep -v "^$1=" "$STATE" 2>/dev/null; echo "$1=$2"; } > "$tmp" && mv "$tmp" "$STATE"
}

send_feishu() {  # $1=标题 $2=正文 $3=模板色
  [ -z "$WEBHOOK" ] && { log "no webhook: $1"; return; }
  WEBHOOK="$WEBHOOK" SECRET="$SECRET" TITLE="$1" BODY="$2" TEMPLATE="${3:-red}" python3 - >> "$LOG" 2>&1 <<'PYEOF'
import os, hmac, hashlib, base64, time, json
from urllib.request import urlopen, Request
ts = str(int(time.time()))
sign = base64.b64encode(hmac.new(f"{ts}\n{os.environ.get('SECRET','')}".encode(),
                                 digestmod=hashlib.sha256).digest()).decode()
card = {"msg_type": "interactive", "timestamp": ts, "sign": sign, "card": {
    "header": {"title": {"tag": "plain_text", "content": os.environ["TITLE"]},
               "template": os.environ["TEMPLATE"]},
    "elements": [{"tag": "div", "text": {"tag": "lark_md", "content": os.environ["BODY"]}},
                 {"tag": "note", "elements": [{"tag": "plain_text", "content": "funnel-watchdog"}]}]}}
try:
    urlopen(Request(os.environ["WEBHOOK"], json.dumps(card).encode(),
                    {"Content-Type": "application/json"}), timeout=10)
except Exception as e:
    print(f"feishu FAIL: {e}")
PYEOF
}

probe() { curl -s --proxy "$PROXY" --max-time 20 -o /dev/null -w '%{http_code}' "$URL"; }

# ── ① Funnel 探测 + 自愈 ─────────────────────────────
code=$(probe)
if [ "$code" = "200" ]; then
  [ "$(get fails)" != "" ] && [ "$(get fails)" != "0" ] && log "恢复正常"
  set_kv fails 0
else
  sleep 10; code2=$(probe)   # 复测一次防抖
  if [ "$code2" = "200" ]; then
    set_kv fails 0
  else
    fails=$(get fails); fails=$(( ${fails:-0} + 1 )); set_kv fails "$fails"
    log "探测失败 x$fails (code=$code/$code2)"
    now_ts=$(date +%s); last_restart=$(get last_restart); last_restart=${last_restart:-0}
    if [ "$fails" -ge 2 ] && [ $(( now_ts - last_restart )) -gt 1800 ]; then
      log "自愈：重启 tailscaled"
      launchctl kickstart -k "gui/$(id -u)/ai.tailscaled-userspace"
      set_kv last_restart "$now_ts"
      sleep 25
      code3=$(probe)
      if [ "$code3" = "200" ]; then
        set_kv fails 0
        send_feishu "🔧 Funnel 已自愈" \
          "公网通路（周报页/速记上传）刚才连续探测失败，已自动重启 tailscaled 恢复。无需操作。" "yellow"
      else
        send_feishu "🔴 Funnel 通路中断" \
          "重启 tailscaled 后仍不通（code=$code3）。速记上传和周报网页暂不可用，需户主A主会话排查（先看 /tmp/tailscaled-us.err）。" "red"
      fi
    fi
  fi
fi

# ── ② 周报送达自检（周日21:15后 / 周一補查）────────────
weekly_check=$(python3 - "$ROOT" 2>&1 <<'PYEOF'
import sys, os
from datetime import datetime, timedelta
root = sys.argv[1]
now = datetime.now()
# 最近应发期：最近一个周日（含今天）
sunday = now - timedelta(days=(now.weekday() + 1) % 7)
due = sunday.replace(hour=21, minute=15, second=0, microsecond=0)
if now < due:
    sys.exit()
marker = os.path.join(root, "work", "last_weekly_sent.txt")
sent = open(marker).read().strip() if os.path.exists(marker) else ""
if sunday.strftime("%Y-%m-%d") in sent:
    sys.exit()
state = os.path.join(root, "work", "funnel-watchdog.state")
key = f"weekly_alerted={sunday:%Y-%m-%d}"
body = open(state).read() if os.path.exists(state) else ""
if key in body:
    sys.exit()
open(state, "a").write(key + "\n")
print(f"周报缺发告警: 应发 {sunday:%m/%d} 21:00, marker={sent!r}")
PYEOF
)
[ -n "$weekly_check" ] && log "$weekly_check"
# 用本次 python 的输出直接判定，不再从累积日志 tail -1 猜——旧写法在本轮无新日志时会
# 反复命中上一轮残留的最后一行，导致已去重的周报缺发也每 10 分钟重复告警（2026-07-20 实测复现）。
if echo "$weekly_check" | grep -q "周报缺发告警"; then
  send_feishu "🔴 省钱周报未发出" \
    "周日 21:00 的周报卡片没有送达账单群（launchd 任务失败或发送异常）。看 /tmp/quick-capture-weekly.err 排查后手动补发：cd ~/Projects/family-finance && python3 analysis/weekly_review.py" "red"
fi

"""飞书鉴权与告警的单一真源。

背景（2026-07-24 事故复盘）：bridge 的 keystore 密钥 = PBKDF2(hostname|username, salt)，
hostname 随 DHCP 漂移后解密失败 → 各处 `secrets get` 静默返回空 → token 挂 → 回执静默失败 3 天。
根治：所有换 token 的消费方统一走这里，密钥直读 daemon 同源的明文文件（不随 hostname 漂移），
keystore 仅作 fallback。新增消费方一律 `from core.feishu_auth import tenant_token`，禁止再裸调 secrets get。

alert()：回执/识别失败的兜底告警。首选发户主A私聊；私聊通道（bot token）本身挂了就降级到
独立群 webhook（飞书自定义机器人 hook，不依赖 bot token，正交通道，token 全挂时仍能到人）。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import subprocess
import time
from pathlib import Path

import requests

ROOT = Path(__file__).parent.parent
APP_ID = "cli_YOUR_APP_ID"  # CC飞书版 bot（账单群 + 户主A私聊均在）
SECRET_FILE = Path.home() / ".lark-channel" / ".appsecret-finance"  # daemon 同源明文，0600
# 独立告警旁路：飞书自定义机器人 webhook（与 bridge-delivery-probe 同一条，运维告警真源）
RECONNECT_SH = Path.home() / ".claude" / "scripts" / "claude-update-reconnect.sh"


def tenant_token() -> str:
    """换 tenant_access_token。密钥优先读明文文件（不随 hostname 漂移），keystore 兜底。"""
    secret = ""
    if SECRET_FILE.exists():
        secret = SECRET_FILE.read_text().strip()
    if not secret:  # fallback：bridge keystore（hostname 未漂移时可用）
        raw = json.loads(subprocess.run(
            ["lark-channel-bridge", "secrets", "get"],
            input=json.dumps({"protocolVersion": "1", "ids": [f"app-{APP_ID}"]}),
            capture_output=True, text=True).stdout)["values"][f"app-{APP_ID}"]
        secret = raw if isinstance(raw, str) else (raw.get("appSecret") or raw.get("secret") or raw.get("value"))
    return requests.post("https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
                         json={"app_id": APP_ID, "app_secret": secret}, timeout=30).json()["tenant_access_token"]


def _receipt_chat() -> str:
    return json.load(open(ROOT / "config" / "intake-schema.json"))["chats"]["receipt"]


def _webhook_conf() -> tuple[str, str]:
    """从 reconnect 脚本读独立 webhook + 签名密钥（与 delivery-probe 同源）。"""
    url = secret = ""
    if RECONNECT_SH.exists():
        for line in RECONNECT_SH.read_text().splitlines():
            if line.startswith("FEISHU_WEBHOOK="):
                url = line.split('"')[1] if '"' in line else ""
            elif line.startswith("FEISHU_SECRET="):
                secret = line.split('"')[1] if '"' in line else ""
    return url, secret


def _webhook_alert(text: str) -> bool:
    """降级通道：独立群 webhook 发一条告警卡。返回是否发出。"""
    url, secret = _webhook_conf()
    if not url:
        return False
    ts = str(int(time.time()))
    sign = base64.b64encode(hmac.new(f"{ts}\n{secret}".encode(), digestmod=hashlib.sha256).digest()).decode()
    card = {"msg_type": "interactive", "timestamp": ts, "sign": sign, "card": {
        "config": {"wide_screen_mode": True},
        "header": {"title": {"tag": "plain_text", "content": "📮 速记回执发送失败"}, "template": "orange"},
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": text}},
            {"tag": "note", "elements": [{"tag": "plain_text",
             "content": "私聊通道故障降级群告警·记录已入库不受影响·走独立 webhook 不依赖 bot"}]},
        ]}}
    try:
        requests.post(url, json=card, timeout=10)
        return True
    except Exception:
        return False


def alert(text: str) -> None:
    """回执/识别失败的兜底告警。先试户主A私聊，私聊通道也挂了降级独立群 webhook。"""
    try:
        from core.send_feishu_file import send_msg  # 延迟 import 避免循环依赖
        send_msg(tenant_token(), _receipt_chat(), "text", {"text": text})
    except Exception as e:
        _webhook_alert(f"{text}\n\n（私聊回执通道失败已降级群告警：{e}）")

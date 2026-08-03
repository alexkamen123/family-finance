"""
从「账单录入群」拉取账单文件并导入（全自动路径）。

背景：lark-channel-bridge 默认只下载图片、不下 xlsx/csv 文件类型；且 bot 需
`im:message.group_msg`(读群消息) + `im:resource`(下载消息资源) 权限。权限补齐后本脚本：
1. 用 CC飞书版 bot(cli_YOUR_APP_ID) 列群消息 → 找文件/图片消息
2. 按发送人定 owner(户主A/户主B)，下载到 bills_raw/
3. 幂等：已处理的 message_id 记 data/processed_msgs.json，不重复
4. 调 import_bills 导入新文件
5. 返回摘要(供 daemon-claude 回群)

用法：python core/fetch_group_bills.py
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import requests
import yaml

ROOT = Path(__file__).parent.parent
APP_ID = "cli_YOUR_APP_ID"  # CC飞书版 bot
SENDER_OWNER = {  # 发送人 open_id → 账单归属方
    "ou_YOUR_OPEN_ID": "户主A",
    "ou_YOUR_OPEN_ID": "户主B",
}
STATE = ROOT / "data" / "processed_msgs.json"


def _token() -> str:
    from core.feishu_auth import tenant_token  # 单一真源：密钥直读明文文件，不随 hostname 漂移
    return tenant_token()


def _chat() -> str:
    return json.load(open(ROOT / "config" / "intake-schema.json"))["chats"]["intake"]


def _processed() -> set:
    return set(json.load(open(STATE))) if STATE.exists() else set()


def fetch() -> dict:
    tok = _token()
    chat = _chat()
    H = {"Authorization": f"Bearer {tok}"}
    done = _processed()
    raw_dir = ROOT / "bills_raw"
    raw_dir.mkdir(exist_ok=True)

    r = requests.get("https://open.feishu.cn/open-apis/im/v1/messages", headers=H,
                     params={"container_id_type": "chat", "container_id": chat,
                             "sort_type": "ByCreateTimeDesc", "page_size": 50}, timeout=30).json()
    if r.get("code") != 0:
        return {"error": f"列群消息失败: {r.get('msg')}（确认已加 im:message.group_msg 权限）"}

    new_files = []
    for m in r["data"]["items"]:
        mid = m["message_id"]
        if mid in done or m.get("msg_type") not in ("file", "image"):
            continue
        try:
            body = json.loads(m.get("body", {}).get("content") or "{}")
        except (json.JSONDecodeError, TypeError):
            continue  # content 为空/非JSON(如部分截图消息)，跳过而非让整批 fetch 中断
        key = body.get("file_key") or body.get("image_key")
        name = body.get("file_name") or f"{mid}.png"
        if not key:
            continue
        rtype = "file" if m["msg_type"] == "file" else "image"
        dl = requests.get(f"https://open.feishu.cn/open-apis/im/v1/messages/{mid}/resources/{key}",
                          headers=H, params={"type": rtype}, timeout=120)
        if dl.status_code != 200:
            print(f"  ⚠️ 下载失败 {name}: {dl.status_code}（确认已加 im:resource 权限）")
            continue
        owner = SENDER_OWNER.get((m.get("sender") or {}).get("id", ""), "户主A")
        path = raw_dir / f"{owner}_{name}"
        path.write_bytes(dl.content)
        new_files.append({"path": str(path), "owner": owner, "name": name, "mid": mid})
        print(f"  ↓ {name} ({owner})")

    # 标记已处理
    done |= {f["mid"] for f in new_files}
    json.dump(sorted(done), open(STATE, "w"))
    return {"new_files": new_files}


def main():
    res = fetch()
    if "error" in res:
        print("❌", res["error"]); return
    files = res["new_files"]
    if not files:
        print("无新账单文件"); return
    print(f"\n拉到 {len(files)} 个新账单文件，导入中…")
    # 按 owner 分组调 import_bills
    by_owner = {}
    for f in files:
        by_owner.setdefault(f["owner"], []).append(f["path"])
    for owner, paths in by_owner.items():
        cmd = [sys.executable, str(ROOT / "import_bills.py"), *paths, "--owner", owner]
        print(f"\n→ import {owner}: {len(paths)} 文件")
        subprocess.run(cmd, cwd=str(ROOT))
    # 关键：推送到飞书主库，否则下次 pull 会冲掉本地新导入
    print("\n→ push 到飞书主库…")
    subprocess.run([sys.executable, str(ROOT / "core" / "lark_sync.py"), "push"], cwd=str(ROOT))
    print(f"\n✅ 共 {len(files)} 个文件已导入并入飞书主库。建议主会话跑 classify_month 精细分类 + 家庭合并复盘。")


if __name__ == "__main__":
    main()

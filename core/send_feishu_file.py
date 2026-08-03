"""
往飞书发文件/文本（默认走 CC飞书版 bot cli_YOUR_APP_ID，规范通道）。

用法：
    python core/send_feishu_file.py <file_path> --chat <chat_id> [--text "附言"]
    python core/send_feishu_file.py --chat <chat_id> --text "纯文本"

chat_id 缺省取 config/intake-schema.json 的 chats.intake（账单录入群）。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import requests

ROOT = Path(__file__).parent.parent
APP_ID = "cli_YOUR_APP_ID"  # CC飞书版 bot（账单群 + 户主A私聊均在）


def _token() -> str:
    from core.feishu_auth import tenant_token  # 单一真源：密钥直读明文文件，不随 hostname 漂移
    return tenant_token()


def _default_chat() -> str:
    return json.load(open(ROOT / "config" / "intake-schema.json"))["chats"]["intake"]


def upload_file(tok: str, path: Path) -> str:
    ext = path.suffix.lower().lstrip(".")
    ftype = ext if ext in ("pdf", "doc", "xls", "ppt", "mp4") else "stream"
    with open(path, "rb") as f:
        r = requests.post("https://open.feishu.cn/open-apis/im/v1/files",
                          headers={"Authorization": f"Bearer {tok}"},
                          data={"file_type": ftype, "file_name": path.name},
                          files={"file": (path.name, f)}, timeout=120).json()
    if r.get("code") != 0:
        raise RuntimeError(f"上传失败: {r.get('msg')}")
    return r["data"]["file_key"]


def send_msg(tok: str, chat: str, msg_type: str, content: dict) -> dict:
    r = requests.post("https://open.feishu.cn/open-apis/im/v1/messages",
                      headers={"Authorization": f"Bearer {tok}"},
                      params={"receive_id_type": "chat_id"},
                      json={"receive_id": chat, "msg_type": msg_type,
                            "content": json.dumps(content, ensure_ascii=False)}, timeout=30).json()
    if r.get("code") != 0:
        raise RuntimeError(f"发消息失败({msg_type}): {r.get('msg')}")
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file", nargs="?")
    ap.add_argument("--chat", default=None)
    ap.add_argument("--text", default=None)
    a = ap.parse_args()
    tok = _token()
    chat = a.chat or _default_chat()
    if a.text:
        send_msg(tok, chat, "text", {"text": a.text})
        print(f"✓ 文本已发 {chat}")
    if a.file:
        fk = upload_file(tok, Path(a.file))
        send_msg(tok, chat, "file", {"file_key": fk})
        print(f"✓ 文件已发 {chat}: {Path(a.file).name}")


if __name__ == "__main__":
    main()

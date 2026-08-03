"""
生成「速记一笔」iPhone 快捷指令安装包（.shortcut），并用 macOS 系统工具签名。

背景：手工在手机上配快捷指令易错（实测：从飞书复制 URL 带富文本 → "无法将多信息
文本转换为URL"）。改为 Mac 上生成签名包发飞书，用户点开即装，零填写。

动作链：截屏(带UUID) → 存相册留底 → POST 截图到接收服务(体=文件,头带token) → 弹"已速记✓"。
截屏输出直接作请求体，省掉"查找照片"，少一个授权点。

用法：python core/build_shortcut.py [--url http://192.168.1.100:8787/capture] [-o 输出.shortcut]
M3 换 Tailscale Funnel 地址后：用 --url 重新出包再发一次。
"""
from __future__ import annotations

import argparse
import plistlib
import subprocess
import sys
import uuid
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent


def build(url: str, token: str, with_note: bool = False) -> dict:
    """with_note=True 生成「带备注」版：截屏后弹输入框，备注 URL 编码后拼进 ?note= 上传。
    绑轻点背面三下，与极速版（两下）并存。"""
    shot = str(uuid.uuid4()).upper()
    ref = {"Value": {"OutputUUID": shot, "OutputName": "截屏", "Type": "ActionOutput"},
           "WFSerializationType": "WFTextTokenAttachment"}
    text = lambda s: {"Value": {"string": s}, "WFSerializationType": "WFTextTokenString"}

    note_actions, wf_url = [], url
    if with_note:
        # ⚠️ 参数栏里的"文本+变量"必须序列化成 WFTextTokenString——
        # 用 WFTextTokenText(多行文本体的类型)会被静默丢弃，URL 栏导入后为空（2026-07-12 实测坑）
        ask, enc = str(uuid.uuid4()).upper(), str(uuid.uuid4()).upper()
        note_actions = [
            {"WFWorkflowActionIdentifier": "is.workflow.actions.ask",
             "WFWorkflowActionParameters": {
                 "UUID": ask, "WFInputType": "Text", "WFAskActionDefaultAnswer": "",
                 "WFAskActionPrompt": "买了什么 / 备注（如：零食、给人人的，可留空）"}},
            {"WFWorkflowActionIdentifier": "is.workflow.actions.urlencode",
             "WFWorkflowActionParameters": {
                 "UUID": enc, "WFEncodeMode": "Encode",
                 "WFInput": {"Value": {"string": "￼", "attachmentsByRange": {
                     "{0, 1}": {"OutputUUID": ask, "OutputName": "提供的输入", "Type": "ActionOutput"}}},
                     "WFSerializationType": "WFTextTokenString"}}},
        ]
        prefix = url + "?note="
        wf_url = {"Value": {"string": prefix + "￼", "attachmentsByRange": {
            f"{{{len(prefix)}, 1}}": {"OutputUUID": enc, "OutputName": "URL 编码的文本",
                                       "Type": "ActionOutput"}}},
            "WFSerializationType": "WFTextTokenString"}
    return {
        "WFWorkflowFileFormatVersion": "2.0",
        "WFWorkflowClientVersion": "2605.0.5",
        "WFWorkflowMinimumClientVersion": 900,
        "WFWorkflowMinimumClientVersionString": "900",
        "WFWorkflowIcon": {"WFWorkflowIconStartColor": 431817727, "WFWorkflowIconGlyphNumber": 59446},
        "WFWorkflowImportQuestions": [],
        "WFWorkflowTypes": [],
        "WFWorkflowInputContentItemClasses": [],
        "WFWorkflowHasShortcutInputVariables": False,
        "WFWorkflowActions": [
            {"WFWorkflowActionIdentifier": "is.workflow.actions.takescreenshot",
             "WFWorkflowActionParameters": {"UUID": shot}},
            {"WFWorkflowActionIdentifier": "is.workflow.actions.savetocameraroll",
             "WFWorkflowActionParameters": {"WFInput": ref}},
            *note_actions,
            {"WFWorkflowActionIdentifier": "is.workflow.actions.downloadurl",
             "WFWorkflowActionParameters": {
                 "WFURL": wf_url, "WFHTTPMethod": "POST", "ShowHeaders": True,
                 "WFHTTPHeaders": {"Value": {"WFDictionaryFieldValueItems": [
                     {"WFItemType": 0, "WFKey": text("X-Capture-Token"), "WFValue": text(token)}]},
                     "WFSerializationType": "WFDictionaryFieldValue"},
                 "WFHTTPBodyType": "File", "WFRequestVariable": ref}},
            {"WFWorkflowActionIdentifier": "is.workflow.actions.notification",
             "WFWorkflowActionParameters": {"WFNotificationActionBody": "已速记 ✓",
                                            "WFNotificationActionSound": False}},
        ],
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://192.168.1.100:8787/capture")
    ap.add_argument("--with-note", action="store_true", help="带备注版（敲三下用）")
    ap.add_argument("-o", "--out", default=None)
    a = ap.parse_args()
    out = a.out or str(ROOT / "work" / ("速记一笔带备注_签名版.shortcut" if a.with_note
                                        else "速记一笔_签名版.shortcut"))
    a.out = out

    cfg = yaml.safe_load(open(ROOT / "config.yaml"))
    token = cfg["quick_capture"]["token"]
    raw = Path(a.out).with_suffix(".unsigned.shortcut")
    with open(raw, "wb") as f:
        plistlib.dump(build(a.url, token, with_note=a.with_note), f, fmt=plistlib.FMT_BINARY)
    r = subprocess.run(["shortcuts", "sign", "--mode", "anyone", "-i", str(raw), "-o", a.out],
                       capture_output=True, text=True)
    raw.unlink(missing_ok=True)
    if r.returncode != 0:
        sys.exit(f"签名失败: {r.stderr}")
    print(f"✅ 已生成签名包 {a.out}（含token勿入git；发群：python core/send_feishu_file.py <包> --chat <私聊id>）")

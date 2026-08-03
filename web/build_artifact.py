"""
把 web/data.json 灌进 web/artifact_template.html，产出可发布的单文件 Artifact 页面。

产物含真实财务数字 → 只落 work/（gitignore），发布走 Claude 的 Artifact 工具（默认私有）。
每次盘点后流程：python web/export_data.py（刷新 data.json）→ 本脚本 → 让 Claude 重新发布同一 URL。

用法：python web/build_artifact.py [-o 输出路径]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).parent.parent


def build(out: Path) -> Path:
    data = json.loads((ROOT / "web" / "data.json").read_text())
    tpl = (ROOT / "web" / "artifact_template.html").read_text()
    marker = "__DATA_JSON__"
    assert marker in tpl, "模板缺 __DATA_JSON__ 占位符"
    # </script> 防拆断：JSON 字符串里出现的话会提前终结 script 块
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(tpl.replace(marker, payload))
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("-o", "--out", default=str(ROOT / "work" / "dashboard_artifact.html"))
    a = ap.parse_args()
    p = build(Path(a.out))
    print(f"✅ 已生成 {p}（含真实数据，勿入 git；数据快照时间见页脚 meta）")

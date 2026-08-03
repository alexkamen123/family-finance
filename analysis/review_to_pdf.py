#!/usr/bin/env python3
"""把复盘 Markdown 渲染成 PDF（pandoc → HTML 套中文 CSS → Chrome headless print-pdf）。

5 月复盘 PDF 当时是手工转的，这里把链路固化下来，月度复盘可复用。

用法：
    python analysis/review_to_pdf.py <input.md> <output.pdf> [--title "标题"]
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

CSS = """
@page { size: A4; margin: 16mm 14mm; }
* { box-sizing: border-box; }
body {
  font-family: -apple-system, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
  color: #1f2430; line-height: 1.62; font-size: 13.5px; margin: 0;
}
h1 { font-size: 23px; color: #12243b; margin: 0 0 4px; letter-spacing: .5px; }
h2 {
  font-size: 16px; color: #12243b; margin: 22px 0 8px; padding: 6px 10px;
  background: linear-gradient(90deg,#eef4ff,#f7faff); border-left: 4px solid #2f6df6; border-radius: 3px;
}
h3 { font-size: 14px; color: #2f4a6b; margin: 14px 0 6px; }
p { margin: 6px 0; }
.sub { color: #6b7686; font-size: 12px; margin: 0 0 14px; }
table { border-collapse: collapse; width: 100%; margin: 8px 0 4px; font-size: 12.5px; }
th, td { border: 1px solid #e3e8f0; padding: 5px 9px; text-align: left; }
th { background: #f2f6fc; color: #26364d; font-weight: 600; }
tr:nth-child(even) td { background: #fafcff; }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
.pos { color: #c0392b; } .neg { color: #1e874b; }
blockquote {
  margin: 8px 0; padding: 8px 12px; background: #fff8e6; border-left: 4px solid #f0b429;
  border-radius: 3px; color: #6b5310; font-size: 12.5px;
}
code { background: #eef2f7; padding: 1px 5px; border-radius: 3px; font-size: 12px; }
ul, ol { margin: 6px 0; padding-left: 22px; }
li { margin: 3px 0; }
hr { border: 0; border-top: 1px solid #e3e8f0; margin: 18px 0; }
strong { color: #12243b; }
.foot { color: #97a1b0; font-size: 11px; margin-top: 20px; text-align: center; }
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("md")
    ap.add_argument("pdf")
    ap.add_argument("--title", default="")
    a = ap.parse_args()

    md = Path(a.md).read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as td:
        css_f = Path(td) / "style.css"
        css_f.write_text(CSS, encoding="utf-8")
        html_f = Path(td) / "doc.html"
        cmd = [
            "pandoc", a.md, "-f", "gfm", "-t", "html5", "-s",
            "--metadata", f"title={a.title or Path(a.md).stem}",
            "-c", str(css_f), "--embed-resources",
            "-o", str(html_f),
        ]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            print("pandoc 失败:", r.stderr, file=sys.stderr)
            return 1
        pdf_out = Path(a.pdf).resolve()
        cmd2 = [
            CHROME, "--headless", "--disable-gpu", "--no-pdf-header-footer",
            f"--print-to-pdf={pdf_out}", f"file://{html_f}",
        ]
        r2 = subprocess.run(cmd2, capture_output=True, text=True)
        if not pdf_out.exists():
            print("Chrome 生成 PDF 失败:", r2.stderr[-500:], file=sys.stderr)
            return 1
    print(f"✅ 已生成 {pdf_out}  ({pdf_out.stat().st_size//1024} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""导出 family-finance 的公开版快照（排除 → 脱敏 → fail-closed 校验）。

流程沿用 baby-records PRD §8.5 的孤儿快照规程，复用其 scripts/backup/sanitize.py：

    git archive HEAD          只取跟踪文件，杜绝 gitignored 的真实账单/db 混入
      → 删 EXCLUDE 清单        含真实财务数字、家人信息的文档一律不进公开仓
      → sanitize --map         真实串 → 占位符
      → sanitize --verify      禁词 grep，命中 ≠ 0 即中止（fail-closed）
      → audit()                通用模式审查（邮箱/IP/UUID/高熵串），第三种视角兜底

为什么是「排除 + 重写」而不是「全量脱敏」：
  本仓文档里的金额是真实家庭财务数据（进展.md 35 处、省钱调研 22 处、
  历史快照 9 处、资产配置 7 处），逐条改写既易漏又无意义——公开仓要展示的是
  方法与架构，不是账本。故整份排除，README 与架构说明另行面向公开读者重写。

用法：
    python3 scripts/export_public.py --out /tmp/ff-public
    python3 scripts/export_public.py --out /tmp/ff-public --dry-run

前置：config/sanitize-map.json（真实映射表，gitignored，勿入库）
      config/forbidden-words.txt（禁词表，gitignored）
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SANITIZER = Path.home() / "Projects/family/baby-records/scripts/backup/sanitize.py"
MAP_FILE = REPO / "config" / "sanitize-map.json"
FORBIDDEN_FILE = REPO / "config" / "forbidden-words.txt"

# 含真实财务数字或家人身份信息，一律不进公开仓。
# 每条都注明了排除理由——将来想放宽某条，先回来读这里为什么当初排除。
# 界线：公开的是**系统**，不是**账本**。
#   系统组成部分（代码 / 架构 / 操作规程 / 技能定义）→ 保留，走脱敏。
#   某月的数据产出（分析报告 / 资产快照）与内部工作记录 → 排除，脱敏无意义且成本高。
EXCLUDE = [
    ("进展.md", "内部工作日志：35 处真实金额 + 完整决策史，对外无意义"),
    ("CLAUDE.md", "内部作业规则，写给自己的"),
    ("docs/省钱功能调研与7月方案_2026-07-12.md", "分析报告：22 处真实消费明细"),
    ("docs/历史快照_2026-06-12.md", "数据快照：9 处真实资产数字"),
    ("docs/资产配置分析_2026-06.md", "分析报告：7 处真实持仓与净资产"),
    ("ship/", "对外素材暂存，不随代码走"),
]


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw)


def archive_tracked(dest: Path) -> int:
    """git archive HEAD → dest。只含跟踪文件，gitignored 的真实数据不可能混入。"""
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".tar", delete=False) as tmp:
        tar_path = Path(tmp.name)
    try:
        with open(tar_path, "wb") as fh:
            subprocess.run(["git", "archive", "--format=tar", "HEAD"],
                           cwd=REPO, stdout=fh, check=True)
        with tarfile.open(tar_path) as tf:
            tf.extractall(dest)
            return len(tf.getnames())
    finally:
        tar_path.unlink(missing_ok=True)


def apply_exclude(root: Path) -> list[str]:
    removed = []
    for rel, reason in EXCLUDE:
        target = root / rel
        if target.is_dir():
            shutil.rmtree(target)
            removed.append(f"{rel}（目录）— {reason}")
        elif target.exists():
            target.unlink()
            removed.append(f"{rel} — {reason}")
    return removed


# 通用敏感模式审查：不依赖禁词表，按「长什么样」而非「是哪个串」来找。
# 存在的理由：禁词表和替换映射出自同一套假设，会一起漏。首轮导出时
# artifact URL、内网 IP、飞书 Base app_token 三处泄露全部是靠这层抓到的，
# 禁词表一个都没拦住——因为我压根没想到要把这些类型写进去。
AUDIT_PATTERNS = [
    ("邮箱", r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-z]{2,}"),
    ("手机号", r"\b1[3-9][0-9]{9}\b"),
    ("身份证/卡号", r"\b[0-9]{15,19}\b"),
    ("内网 IP", r"\b192\.168\.[0-9]{1,3}\.[0-9]{1,3}\b"),
    ("公网 IP", r"\b(?!127\.|0\.|192\.168\.|10\.)[0-9]{1,3}(?:\.[0-9]{1,3}){3}\b"),
    ("UUID", r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"),
    ("高熵串（疑似 token/key）", r"\b[A-Za-z0-9]{25,}\b"),
]

# 审查结果里这些是已知安全的：占位符本身、iOS 快捷指令字段名、示例 IP。
AUDIT_ALLOW = re.compile(
    r"placeholder|your[-_]|^WF[A-Z]|192\.168\.1\.100|^[0-9.]+$", re.I
)


def audit(root: Path) -> list[str]:
    """按模式扫描，返回可疑命中。这层是「第三种视角」，与禁词表互不依赖。"""
    hits: list[str] = []
    text_ext = {".py", ".md", ".json", ".yaml", ".yml", ".txt", ".plist",
                ".html", ".sh", ".cfg", ".ini", ".example"}
    for f in sorted(root.rglob("*")):
        if not f.is_file() or f.suffix not in text_ext:
            continue
        try:
            content = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for label, pat in AUDIT_PATTERNS:
            for m in set(re.findall(pat, content)):
                if AUDIT_ALLOW.search(m):
                    continue
                hits.append(f"{f.relative_to(root)}: [{label}] {m}")
    return hits


def main() -> int:
    ap = argparse.ArgumentParser(description="导出 family-finance 公开版快照")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--dry-run", action="store_true", help="只打印计划，不写盘")
    args = ap.parse_args()

    if args.dry_run:
        print("[dry-run] 将排除：")
        for rel, reason in EXCLUDE:
            print(f"  - {rel:52s} {reason}")
        print(f"[dry-run] 脱敏映射：{MAP_FILE}")
        print(f"[dry-run] 禁词表：  {FORBIDDEN_FILE}")
        return 0

    for f in (SANITIZER, MAP_FILE, FORBIDDEN_FILE):
        if not f.exists():
            print(f"[ERROR] 缺少 {f}", file=sys.stderr)
            return 1

    out = args.out.resolve()
    if out.exists():
        shutil.rmtree(out)

    n = archive_tracked(out)
    print(f"[1/5] git archive → {n} 个跟踪文件")

    removed = apply_exclude(out)
    print(f"[2/5] 排除 {len(removed)} 项：")
    for r in removed:
        print(f"      - {r}")

    r = run([sys.executable, str(SANITIZER), "--map", str(MAP_FILE), "--root", str(out)])
    print(f"[3/5] 脱敏完成\n{r.stdout.rstrip()}")

    v = subprocess.run(
        [sys.executable, str(SANITIZER), "--verify", str(FORBIDDEN_FILE), "--root", str(out)],
        capture_output=True, text=True,
    )
    if v.returncode != 0:
        print("[4/5] ✗ 禁词校验未通过，以下命中必须先处理（未产出可用快照）：",
              file=sys.stderr)
        print(v.stdout, file=sys.stderr)
        return 1
    print("[4/5] ✓ 禁词校验通过（零命中）")

    hits = audit(out)
    if hits:
        print(f"[5/5] ✗ 模式审查发现 {len(hits)} 处可疑，必须逐条确认后才可发布：",
              file=sys.stderr)
        for h in hits:
            print(f"      {h}", file=sys.stderr)
        print("\n确认是误报后，把它加进 AUDIT_ALLOW；是真泄露就补进 sanitize-map.json。",
              file=sys.stderr)
        return 1
    print(f"[5/5] ✓ 模式审查通过（零可疑）\n\n快照就绪：{out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

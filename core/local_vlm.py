"""
本地 VLM（Qwen3-VL-4B via MLX）：OCR 降级链的第二级。

为什么走 subprocess 而不是 import：mlx-vlm 装在 `~/.venvs/baby-vision`（py3.11），
本项目跑在 anaconda —— 两个环境不互通。调用形态和 `llm_router._claude()` 调
claude CLI 完全一致：子进程、文本进文本出、失败抛异常交上层继续降级。

模型权重复用 baby-records 视觉看护那套（`~/.cache/huggingface`，4.6G），不重复下载。

**它的价值不只是"再多一层兜底"**：本地推理不吃 Claude 额度、不过 GFW、不进
bridge 的 transcript（不会像主会话读图那样滚 token 雪球），所以额度耗尽、代理挂掉、
网络不通这三种故障它都不受影响。
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

DEFAULT_VENV_PY = str(Path.home() / ".venvs" / "baby-vision" / "bin" / "python")
DEFAULT_MODEL = "mlx-community/Qwen3-VL-4B-Instruct-4bit"
_WORKER = str(Path(__file__).parent / "_vlm_worker.py")


def available(venv_python: str | None = None) -> bool:
    """本地 VLM 是否可用。不可用不算错误——只是这一级降级跳过，继续往下沉。"""
    # expanduser 不能省：config.yaml 里习惯写 ~/.venvs/...，yaml 读出来是字面量 "~"，
    # 不展开会让 os.access 恒假 —— 表现为这级降级被静默跳过，最难查的那种失效。
    py = os.path.expanduser(venv_python or DEFAULT_VENV_PY)
    return os.access(py, os.X_OK) and os.path.exists(_WORKER)


def recognize(
    image_path: str,
    prompt: str,
    venv_python: str | None = None,
    model: str | None = None,
    max_tokens: int = 800,
    timeout: int = 300,
) -> str:
    """
    本地识图。失败抛异常，由 llm_router 决定继续降级还是放弃。

    timeout 给到 300s 是因为首次调用要 load 4B 权重（冷启动几十秒），
    之后每次子进程都重新 load —— 降级路径是应急用的，不值得为它常驻一个模型进程。
    """
    py = os.path.expanduser(venv_python or DEFAULT_VENV_PY)
    if not available(py):
        raise RuntimeError(f"本地 VLM 不可用：venv 缺失或不可执行 {py}")
    if not os.path.exists(image_path):
        raise FileNotFoundError(f"图片不存在：{image_path}")

    fd, out_path = tempfile.mkstemp(suffix=".txt", prefix="vlm_out_")
    os.close(fd)
    try:
        r = subprocess.run(
            [py, _WORKER,
             "--image", str(image_path),
             "--prompt", prompt,
             "--out", out_path,
             "--model", model or DEFAULT_MODEL,
             "--max-tokens", str(max_tokens)],
            capture_output=True, text=True, timeout=timeout,
        )
        if r.returncode != 0:
            raise RuntimeError(
                f"本地 VLM 失败(code={r.returncode}): {(r.stderr or '')[-300:]}"
            )
        text = Path(out_path).read_text(encoding="utf-8").strip()
        if not text:
            raise RuntimeError("本地 VLM 返回空")
        return text
    finally:
        os.unlink(out_path)


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print(f"用法: python core/local_vlm.py <图片路径> [提示词]")
        print(f"可用性: {available()}  venv={DEFAULT_VENV_PY}")
        sys.exit(1)
    q = sys.argv[2] if len(sys.argv) > 2 else "描述这张图片里的所有文字内容"
    print(recognize(sys.argv[1], q))

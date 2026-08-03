"""
模型路由：Claude 主 → DeepSeek 兜底。

「Claude 额度」= 你的 Claude Code 订阅，所以主路调用 `claude -p`（headless）
走订阅，不需要 Anthropic API key。额度耗尽 / CLI 失败时自动切 DeepSeek API。

任务分两类：
- 文本（分类纠错、月报洞察）：Claude → DeepSeek，完全等效。
- 图片 OCR（云闪付截图）：Claude(多模态) → 本地 Qwen3-VL → macOS Vision。
  DeepSeek 是纯文本模型识不了图，所以图片这条链一个 DeepSeek 都不经过。

  中间这级是本机 MLX 跑的 Qwen3-VL-4B（复用 baby-records 视觉看护的 venv 与权重）。
  加它是因为两头都不够：Vision 只会逐行识字，给不出「哪个数对应哪一项」；
  而用另一个云端付费额度兜底等于没兜——「Claude 额度耗尽」恰恰是最该救的场景，
  同期别家额度大概率也见底。本地推理不吃额度、不过 GFW，故障域才真正分离。
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Optional

import requests
import yaml

_CFG = None


def cfg() -> dict:
    global _CFG
    if _CFG is None:
        _CFG = yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))
    return _CFG


class LLMResult:
    def __init__(self, text: str, provider: str):
        self.text = text
        self.provider = provider  # claude / deepseek / local_vlm / vision

    def __repr__(self):
        return f"<{self.provider}> {self.text[:60]}"


# ── 主路：Claude Code CLI（headless）──────────────────────────────────
def _claude(prompt: str, system: Optional[str] = None, timeout: int = 120) -> str:
    """调用 claude -p 走订阅额度。失败抛异常，由路由层兜底。"""
    cmd = ["claude", "-p", prompt]
    if system:
        cmd += ["--append-system-prompt", system]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"claude CLI 失败(code={r.returncode}): {r.stderr[:200]}")
    out = r.stdout.strip()
    if not out:
        raise RuntimeError("claude CLI 返回空")
    return out


# ── 兜底：DeepSeek API（文本）─────────────────────────────────────────
def _deepseek(prompt: str, system: Optional[str] = None, timeout: int = 120) -> str:
    c = cfg()["llm"]["deepseek"]
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    resp = requests.post(
        f"{c['base_url']}/chat/completions",
        headers={"Authorization": f"Bearer {c['api_key']}", "Content-Type": "application/json"},
        json={"model": c["model"], "messages": messages, "stream": False},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"].strip()


def complete(prompt: str, system: Optional[str] = None, prefer: Optional[str] = None) -> LLMResult:
    """
    文本补全。prefer='deepseek' 可强制走兜底（省 Claude 额度时用）。
    默认：Claude 主 → 失败自动 DeepSeek。
    """
    if prefer == "deepseek":
        return LLMResult(_deepseek(prompt, system), "deepseek")
    try:
        return LLMResult(_claude(prompt, system), "claude")
    except Exception as e:
        print(f"⚠️  Claude 不可用({e})，降级 DeepSeek")
        return LLMResult(_deepseek(prompt, system), "deepseek")


# ── 兜底二级：本地 Qwen3-VL（MLX，离线、不吃额度）────────────────────
def _local_vlm(image_path: str, prompt: str) -> str:
    """跨 venv 调本机 VLM。失败抛异常，由路由层继续往 Vision 沉。"""
    c = (cfg().get("llm") or {}).get("local_vlm") or {}
    if not c.get("enabled", True):
        raise RuntimeError("本地 VLM 已在 config.yaml 中关闭")
    # 延迟 import：不做 OCR 的调用方不必背这个依赖；
    # 双路径是为了 `python core/llm_router.py` 自测时 sys.path[0] 是 core/ 而非项目根。
    try:
        from core import local_vlm as _lv
    except ImportError:
        import local_vlm as _lv
    return _lv.recognize(
        image_path, prompt,
        venv_python=c.get("venv_python"),
        model=c.get("model"),
        max_tokens=c.get("max_tokens", 800),
        timeout=c.get("timeout", 300),
    )


# ── 图片 OCR：Claude 多模态 → 本地 Qwen3-VL → macOS Vision ──────────
def ocr_image(image_path: str, prompt: str = "识别这张账单图片的日期、商户、金额、银行卡尾号，逐条列出") -> LLMResult:
    """
    云闪付等截图 OCR。三级降级，每级各救一种故障：
      Claude     —— 正常态，最强
      本地 VLM   —— 救「额度耗尽 / 网络或代理挂掉」，能理解表格结构
      macOS Vision —— 救「本地 venv 或权重也没了」，只保证识出字
    """
    try:
        # claude CLI 读图：prompt 内引用文件路径，Claude Code 可读取本地图片
        text = _claude(f"{prompt}\n\n图片路径：{image_path}")
        return LLMResult(text, "claude")
    except Exception as e:
        print(f"⚠️  Claude OCR 不可用({e})，降级本地 Qwen3-VL")

    try:
        return LLMResult(_local_vlm(image_path, prompt), "local_vlm")
    except Exception as e:
        print(f"⚠️  本地 VLM 不可用({e})，降级 macOS Vision")

    return LLMResult(_macos_vision(image_path), "vision")


def _macos_vision(image_path: str, timeout: int = 60) -> str:
    """macOS 自带 Vision 框架 OCR（离线、免费）。需 pyobjc，缺失则给提示。"""
    try:
        import Vision  # type: ignore
        from Foundation import NSURL  # type: ignore
        from Quartz import CIImage  # type: ignore
    except ImportError:
        return ("[OCR降级失败] 需安装 pyobjc 启用本地 Vision：\n"
                "  pip install pyobjc-framework-Vision pyobjc-framework-Quartz\n"
                f"  或手动核对图片：{image_path}")
    url = NSURL.fileURLWithPath_(image_path)
    img = CIImage.imageWithContentsOfURL_(url)
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLanguages_(["zh-Hans", "en"])
    handler = Vision.VNImageRequestHandler.alloc().initWithCIImage_options_(img, None)
    handler.performRequests_error_([req], None)
    lines = []
    for obs in req.results() or []:
        cand = obs.topCandidates_(1)
        if cand:
            lines.append(cand[0].string())
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    prefer = sys.argv[1] if len(sys.argv) > 1 else None
    r = complete("用一句话说明：家庭记账里为什么要排除'交易关闭'状态的支出？", prefer=prefer)
    print(f"\n[{r.provider}] {r.text}")

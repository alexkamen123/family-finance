#!/usr/bin/env python3
"""
本地 VLM 推理 worker —— **必须用 ~/.venvs/baby-vision 的 python 跑**，不是本项目主环境。

家里两个 python 环境互不相通：
  - family-finance（含 llm_router）跑在 anaconda
  - mlx-vlm 装在 ~/.venvs/baby-vision（py3.11，baby-records 视觉看护建的）
所以本脚本作为独立进程被 local_vlm.py 用 subprocess 拉起，文本进、文本出。

结果写 --out 文件而不是 stdout：mlx_vlm 加载模型时会往 stdout 打进度，
混进结果里会污染上层解析。
"""
import argparse
import re
import sys

DEFAULT_MODEL = "mlx-community/Qwen3-VL-4B-Instruct-4bit"

# 某个 1-3 字符的模式连续重复 20 次以上 = 贪心解码可能陷进死循环了。
# 实测样本：账单图 + 短 prompt 时 4B 吐出 "2000000000…"（几百个 0）。
_DEGENERATE = re.compile(r"(.{1,3}?)\1{19,}", re.S)

# 分隔线/表格边框是正常排版，不是退化——`---`、`===`、`|---|---|` 都会命中上面的正则
_DECORATIVE = set("-=*_~ |#+.\n\t")


def looks_degenerate(text: str) -> bool:
    """
    判退化要同时满足：重复片段不是装饰性排版、且长到占据输出主体。
    只看"有没有重复"会把 markdown 分隔线误杀（实测 30 个连字符即命中），
    白白触发重试甚至放弃识别。
    """
    m = _DEGENERATE.search(text)
    if not m:
        return False
    seg = m.group(0)
    if set(seg) <= _DECORATIVE:
        return False
    # 真退化时模型会一路吐到 max_tokens，重复段几乎占满输出
    return len(seg) >= 40 and len(seg) >= len(text) * 0.3


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--prompt", required=True)
    ap.add_argument("--out", required=True, help="结果写到这个文件（避免 stdout 污染）")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--max-tokens", type=int, default=800)
    ap.add_argument("--repetition-penalty", type=float, default=1.15)
    args = ap.parse_args()

    try:
        from mlx_vlm import load, generate, apply_chat_template
        from mlx_vlm.utils import load_config
    except ImportError as e:
        print(f"[vlm_worker] mlx_vlm 不可用：{e}", file=sys.stderr)
        return 2

    model, processor = load(args.model)
    config = load_config(args.model)
    prompt = apply_chat_template(processor, config, args.prompt, num_images=1)

    def gen(rep_penalty, max_tokens):
        # repetition_penalty 不能省：4B 贪心解码会陷入重复退化。baby-records 视觉 POC
        # 实测过 "2222…" 死循环；账单 OCR 输出本身就是长数字串，更容易触发——
        # 本项目实测 short prompt 下会吐几百个 "0"。
        result = generate(
            model, processor, prompt,
            image=[args.image],
            max_tokens=max_tokens,
            temp=0.0,
            repetition_penalty=rep_penalty,
            verbose=False,
        )
        return getattr(result, "text", str(result)).strip()

    text = gen(args.repetition_penalty, args.max_tokens)

    # 退化就提高惩罚重试一次（沿用 watch_poc 的 1.15 → 1.3 策略）
    if looks_degenerate(text):
        print("[vlm_worker] 检测到重复退化，提高 repetition_penalty 重试", file=sys.stderr)
        text = gen(max(args.repetition_penalty, 1.3), args.max_tokens + 100)

    # 仍然退化 → 主动失败，让上层继续降级到 Vision。
    # **绝不把退化输出当结果返回**：一串 "0" 进了账单解析器就是一笔金额，
    # 返回看似正常的垃圾比明确失败危险得多（数据准确性 > 可用性）。
    if looks_degenerate(text):
        print("[vlm_worker] 重试后仍退化，判定本次识别失败", file=sys.stderr)
        return 3

    with open(args.out, "w", encoding="utf-8") as f:
        f.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""
OCR 三级降级链回归测试：Claude → 本地 Qwen3-VL → macOS Vision。

**为什么必须有这个测试**：降级链的失效是静默的——上游挂了照样返回文本，
不看 provider 根本发现不了它掉到了哪一级、甚至掉到地上。2026-07-31 首次接入
本地 VLM 时就实测到：macOS Vision 那级因 anaconda 缺 pyobjc 早已断掉，
返回的是一句「请安装 pyobjc」的提示当识别结果，而代码逻辑完全正确、review 看不出来。

跑：
    ~/opt/anaconda3/bin/python3 -m pytest tests/test_ocr_fallback.py -v
    # 跳过真跑模型的慢用例（约 30s/次，含冷启动加载 4B 权重）：
    ~/opt/anaconda3/bin/python3 -m pytest tests/test_ocr_fallback.py -v -m "not slow"
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import llm_router, local_vlm  # noqa: E402

# PIL 打不开 PingFang.ttc（集合字体），按序挑一个能用的中文字体
FONT_CANDS = [
    "/System/Library/Fonts/Supplemental/Songti.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
]

ROWS = [
    ("2026-07-15", "盒马鲜生", "-128.50"),
    ("2026-07-16", "滴滴出行", "-34.00"),
    ("2026-07-18", "星巴克咖啡", "-42.00"),
    ("2026-07-20", "国家电网", "-215.60"),
]


def _boom(msg):
    def _f(*a, **k):
        raise RuntimeError(msg)
    return _f


@pytest.fixture(scope="module")
def bill_image(tmp_path_factory):
    """合成账单图。绝不用真实账单——隐私红线，测试数据必须是虚构的。"""
    from PIL import Image, ImageDraw, ImageFont

    def pick(size):
        for path in FONT_CANDS:
            try:
                return ImageFont.truetype(path, size, index=0)
            except OSError:
                continue
        pytest.skip("本机找不到可用中文字体，跳过 OCR 测试")

    f_big, f = pick(26), pick(22)
    img = Image.new("RGB", (640, 420), "white")
    d = ImageDraw.Draw(img)
    d.text((30, 24), "云闪付 · 交易记录", fill="black", font=f_big)
    y = 80
    for date, merchant, amt in ROWS:
        d.text((30, y), date, fill="black", font=f)
        d.text((200, y), merchant, fill="black", font=f)
        d.text((460, y), amt, fill="black", font=f)
        y += 46
    d.text((30, y + 24), "招商银行信用卡 (尾号 6225)", fill="black", font=f)
    d.text((30, y + 62), "合计支出：420.10 元", fill="black", font=f)

    p = tmp_path_factory.mktemp("ocr") / "bill.png"
    img.save(p)
    return str(p)


def test_normal_path_uses_claude(bill_image, monkeypatch):
    """正常态不该触发任何降级。"""
    monkeypatch.setattr(llm_router, "_claude", lambda *a, **k: "CLAUDE-OK")
    assert llm_router.ocr_image(bill_image).provider == "claude"


@pytest.mark.slow
@pytest.mark.skipif(not local_vlm.available(), reason="本机未装 baby-vision venv")
def test_claude_down_falls_back_to_local_vlm(bill_image, monkeypatch):
    """Claude 额度耗尽 → 本地 VLM 顶上，且必须真识别出内容而不只是路由走通。"""
    monkeypatch.setattr(llm_router, "_claude", _boom("模拟：Claude 额度耗尽"))
    r = llm_router.ocr_image(
        bill_image, "逐条列出这张账单的日期、商户、金额。只输出图里真实存在的内容。"
    )
    assert r.provider == "local_vlm"
    assert "盒马" in r.text or "128.50" in r.text, f"本地 VLM 未识别出内容：{r.text[:120]}"


def test_both_down_falls_back_to_vision(bill_image, monkeypatch):
    """两级都挂 → Vision 保底。断言它真识字，而不是回一句缺依赖的提示。"""
    monkeypatch.setattr(llm_router, "_claude", _boom("模拟：Claude 挂"))
    monkeypatch.setattr(llm_router, "_local_vlm", _boom("模拟：venv 缺失"))
    r = llm_router.ocr_image(bill_image)
    assert r.provider == "vision"
    assert "需安装 pyobjc" not in r.text, "降级链最后一环是断的：anaconda 缺 pyobjc"


def test_disabled_local_vlm_is_skipped(bill_image, monkeypatch):
    """config 关掉本地 VLM 时应跳过该级，而不是报错中断整条链。"""
    import copy

    c = copy.deepcopy(llm_router.cfg())
    c["llm"]["local_vlm"]["enabled"] = False
    monkeypatch.setattr(llm_router, "cfg", lambda: c)
    monkeypatch.setattr(llm_router, "_claude", _boom("模拟：Claude 挂"))
    assert llm_router.ocr_image(bill_image).provider == "vision"


NORMAL_VLM_OUTPUT = """20

日期：2026-07-15，商户：盒马鲜生，金额：-128.50
日期：2026-07-16，商户：滴滴出行，金额：-34.00

招商银行信用卡（尾号 6225）
合计支出：420.10 元"""


@pytest.mark.parametrize(
    "text, expected, why",
    [
        ("2" + "0" * 300, True, "真退化：4B 实测吐出的几百个 0"),
        (NORMAL_VLM_OUTPUT, False, "正常账单输出不该被判退化"),
        ("结果如下\n" + "-" * 30 + "\n合计 100", False, "分隔线是排版，误杀会白白降级"),
        ("| 日期 | 商户 |\n|" + "-" * 24 + "|\n| 7-15 | 盒马 |", False, "markdown 表格边框"),
        ("合计支出：420.10 元", False, "短文本"),
    ],
)
def test_degeneration_detector(text, expected, why):
    """
    退化检测是数据准确性的闸门：漏判 → 一串 0 当成金额进账；
    误判 → 正常输出被判失败、白白掉到只会识字的 Vision。两头都不能错。
    """
    from core._vlm_worker import looks_degenerate

    assert looks_degenerate(text) is expected, why


@pytest.mark.skipif(not local_vlm.available(), reason="本机未装 baby-vision venv")
def test_venv_path_tilde_is_expanded():
    """
    回归保护：config.yaml 里习惯写 ~/.venvs/...，yaml 读出来是字面量 "~"。
    不做 expanduser 会让 os.access 恒假 → 这级降级被静默跳过，最难查的那种失效。
    """
    assert local_vlm.available("~/.venvs/baby-vision/bin/python")

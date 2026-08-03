"""
敲背截图速记 · 接收服务（launchd 常驻，见 config/ai.quick-capture.plist）。

iPhone 快捷指令把截图作为**原始请求体**(File body) POST 过来：
    POST /capture      Header: X-Capture-Token: <config.yaml quick_capture.token>
    GET  /health       存活探测

收到即存盘并立刻返回 200（快捷指令不用等 LLM），识别/入库/回执在后台线程完成。
仅标准库，无 Flask 依赖。端口/token/归属人读 config.yaml 的 quick_capture 节。
"""
from __future__ import annotations

import hmac
import json
import sys
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
from core.llm_router import cfg
from core.quick_capture import process

MAX_BYTES = 15 * 1024 * 1024
MAGIC = {b"\xff\xd8\xff": ".jpg", b"\x89PNG": ".png"}


def _qc_cfg() -> dict:
    c = cfg().get("quick_capture") or {}
    if not c.get("token"):
        raise SystemExit("config.yaml 缺 quick_capture.token（openssl rand -hex 16 生成后填入）")
    return c


class Handler(BaseHTTPRequestHandler):
    def _reply(self, code: int, body: dict):
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        from urllib.parse import urlparse, parse_qs
        u = urlparse(self.path)
        if u.path == "/health":
            self._reply(200, {"ok": True})
        elif u.path == "/weekly":
            # 省钱周报网页（weekly_review.py 每周日生成）。走 Funnel 公网可达，
            # 含真实金额 → 必须带 k=<quick_capture.token> 才给看
            qc = self.server.qc_cfg  # type: ignore[attr-defined]
            k = (parse_qs(u.query).get("k") or [""])[0]
            if not hmac.compare_digest(k, qc["token"]):
                return self._reply(401, {"ok": False, "msg": "bad token"})
            page = ROOT / "work" / "weekly_report.html"
            if not page.exists():
                return self._reply(404, {"ok": False, "msg": "周报尚未生成"})
            data = ("<!doctype html><html><head><meta charset='utf-8'>"
                    "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                    "</head><body>" + page.read_text() + "</body></html>").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
        else:
            self._reply(404, {"ok": False})

    def do_POST(self):
        qc = self.server.qc_cfg  # type: ignore[attr-defined]
        from urllib.parse import urlparse, parse_qs, unquote
        u = urlparse(self.path)
        if u.path != "/capture":
            return self._reply(404, {"ok": False})
        note = unquote((parse_qs(u.query).get("note") or [""])[0]).strip()[:100]
        if not hmac.compare_digest(self.headers.get("X-Capture-Token", ""), qc["token"]):
            return self._reply(401, {"ok": False, "msg": "bad token"})
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 < n <= MAX_BYTES:
            return self._reply(413, {"ok": False, "msg": f"size {n}"})
        body = self.rfile.read(n)
        ext = next((e for m, e in MAGIC.items() if body.startswith(m)), None)
        if not ext:
            return self._reply(415, {"ok": False, "msg": "not jpeg/png"})

        now = datetime.now()
        out = ROOT / "data" / "quick_captures" / now.strftime("%Y-%m")
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"capture_{now.strftime('%Y%m%d_%H%M%S_%f')}{ext}"
        path.write_bytes(body)

        # 立刻 200，识别/入库/回执后台做——快捷指令拿到响应即结束，用户零等待
        owner = self.headers.get("X-Capture-Owner") or qc.get("owner", "户主A")
        threading.Thread(target=self._process, args=(str(path), owner, note), daemon=True).start()
        self._reply(200, {"ok": True, "saved": path.name})

    def _process(self, path: str, owner: str, note: str = ""):
        try:
            process(path, owner=owner, note=note)
        except Exception as e:  # 后台线程兜底：任何异常不带崩服务
            print(f"❌ 处理失败 {path}: {e}", flush=True)

    def log_message(self, fmt, *args):  # 精简访问日志
        print(f"{self.address_string()} {fmt % args}", flush=True)


def main():
    qc = _qc_cfg()
    port = int(qc.get("port", 8787))
    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    srv.qc_cfg = qc  # type: ignore[attr-defined]
    print(f"✅ quick-capture 监听 :{port}（POST /capture，token 鉴权）", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()

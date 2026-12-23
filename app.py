"""FinSight local workstation. Run python app.py --open."""

import argparse
import json
import os
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from agent import PROVIDERS, answer
from finance import BASE, METRICS, SYMBOLS, fetch, rows, snapshot

data = snapshot()
lock = threading.Lock()
CACHE = BASE / ".cache"
tested = set()


def refresh(symbol):
    if symbol not in SYMBOLS:
        raise ValueError("未知公司")
    if not lock.acquire(blocking=False):
        raise ValueError("已有刷新任务，请稍候")
    try:
        updated = fetch(symbol)
        if max(updated) < max(data[symbol]):
            raise ValueError("数据源返回较旧的快照，保留原数据")
        CACHE.mkdir(exist_ok=True)
        tmp = CACHE / (symbol + ".tmp")
        tmp.write_text(json.dumps(updated), encoding="utf-8")
        tmp.replace(CACHE / (symbol + ".json"))
        data[symbol] = updated
    finally:
        lock.release()


def dashboard():
    years = sorted({int(y) for item in data.values() for y in item})
    return {
        "symbols": {s: v[1] for s, v in SYMBOLS.items()},
        "metrics": METRICS,
        "series": {y: rows(data, SYMBOLS, y) for y in years},
        "providers": {
            s: {"model": model, "enabled": not var or bool(os.getenv(var))}
            for s, (_, var, model) in PROVIDERS.items()
        },
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, value, status=200, kind="application/json"):
        raw = (
            value
            if isinstance(value, bytes)
            else json.dumps(value, ensure_ascii=False).encode()
        )
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'",
        )
        self.end_headers()
        self.wfile.write(raw)

    def allowed(self):
        port = self.server.server_port
        host = self.headers.get("Host")
        return (
            host in (f"localhost:{port}", f"127.0.0.1:{port}")
            and self.headers.get("Origin", "http://" + host) == "http://" + host
        )

    def do_GET(self):
        if not self.allowed():
            return self.send({}, 403)
        path = urlsplit(self.path).path
        if path == "/api/data":
            return self.send(dashboard())
        if path == "/api/status":
            return self.send({"verified": sorted(tested)})
        static = {
            "/": ("index.html", "text/html"),
            "/style.css": ("style.css", "text/css"),
            "/ui.js": ("ui.js", "text/javascript"),
        }
        if path in static:
            name, mime = static[path]
            return self.send((BASE / name).read_bytes(), kind=mime)
        self.send({}, 404)

    def do_POST(self):
        if not self.allowed() or self.headers.get_content_type() != "application/json":
            return self.send({}, 403)
        try:
            n = int(self.headers.get("Content-Length", 0))
            if not 0 < n < 32768:
                raise ValueError("请求大小无效")
            payload = json.loads(self.rfile.read(n))
            if self.path == "/api/ask":
                result = answer(data, payload)
                if result["provider"] != "offline" and result["summary"]:
                    tested.add(result["provider"])
            elif self.path == "/api/refresh":
                refresh(payload["symbol"])
                result = dashboard()
            else:
                return self.send({}, 404)
        except ValueError as e:
            return self.send({"error": str(e)[:160]}, 400)
        except (OSError, TimeoutError):
            return self.send(
                {
                    "error": "连接外部服务失败，请检查网络、服务地址或本地模型。已保留原数据。"
                },
                502,
            )
        except (KeyError, IndexError, TypeError, AttributeError, OverflowError):
            return self.send({"error": "参数或上游响应格式有误。请检查输入。"}, 400)
        self.send(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    for s in SYMBOLS:
        path = CACHE / (s + ".json")
        if path.exists():
            saved = json.loads(path.read_text(encoding="utf8"))
            if max(saved) >= max(data[s]):
                data[s] = saved
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{server.server_port}"
    print("FinSight: " + url, flush=True)
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()

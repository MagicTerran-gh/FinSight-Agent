"""Exercise actual HTTP serialization and tool dispatch without a paid key."""

import json
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import patch

import agent
from finance import snapshot


class Inference(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, self.headers.get("Authorization"), body))
        if "tools" in body:
            args = {"symbols": ["NVDA", "AMD"], "metric": "margin", "year": 2025}
            message = {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "trend", "arguments": json.dumps(args)},
                    }
                ],
            }
        else:
            message = {"role": "assistant", "content": "两家公司的毛利率均上升。"}
        payload = json.dumps({"choices": [{"message": message}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class TestProvider(unittest.TestCase):
    def test_two_rounds(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Inference)
        server.calls = []
        Thread(target=server.serve_forever, daemon=True).start()
        endpoint = f"http://127.0.0.1:{server.server_port}/chat/completions"
        try:
            with patch.dict(
                agent.PROVIDERS, {"deepseek": (endpoint, "TEST_KEY", "deepseek-flash")}
            ):
                result = agent.answer(
                    snapshot(),
                    {
                        "provider": "deepseek",
                        "key": "test-only",
                        "question": "比较英伟达和AMD毛利率走势",
                        "symbols": ["AAPL"],
                        "year": 2025,
                        "metric": "revenue",
                    },
                )
            first, second = server.calls
            self.assertEqual(first[:2], ("/chat/completions", "Bearer test-only"))
            self.assertEqual(first[2]["model"], "deepseek-flash")
            self.assertEqual(first[2]["thinking"]["type"], "disabled")
            self.assertEqual(len(first[2]["tools"]), 3)
            tool = second[2]["messages"][-2]
            self.assertEqual(tool["tool_call_id"], "call_1")
            self.assertIn("74.99%", tool["content"])
            self.assertIn("49.52%", tool["content"])
            self.assertEqual(result["action"], "trend")
            self.assertIn("上升", result["summary"])
            self.assertNotIn("test-only", str(result))
        finally:
            server.shutdown()
            server.server_close()

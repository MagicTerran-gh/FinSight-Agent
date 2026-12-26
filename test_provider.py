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
            name = "trend"
            if body["tools"][0]["function"]["name"] == "Plan":
                name = "Plan"
                args = dict(
                    symbols=["AMD", "NVDA"],
                    years=[2023, 2024, 2025],
                    metrics=["margin"],
                    action="trend",
                    unsupported=[],
                    clarification="",
                )
            message = {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args)},
                    }
                ],
            }
        else:
            message = {"role": "assistant", "content": "两家公司的毛利率均上升。"}
            if "documents" in body["messages"][-1]["content"]:
                message["content"] = "毛利率可按财年对比 [F1]。口径详见说明 [D1]。"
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

    def test_structured_graph_over_http(self):
        from research import Task
        from workflow import run_graph

        server = ThreadingHTTPServer(("127.0.0.1", 0), Inference)
        server.calls = []
        Thread(target=server.serve_forever, daemon=True).start()
        endpoint = f"http://127.0.0.1:{server.server_port}/chat/completions"
        try:
            with patch.dict(
                agent.PROVIDERS, {"deepseek": (endpoint, "TEST_KEY", "fixture")}
            ):
                task = Task(
                    question="比较英伟达和AMD近三年毛利率",
                    year=2025,
                    metric="margin",
                    symbols=["AMD"],
                    key="test-only",
                    provider="deepseek",
                )
                draft = list(run_graph(snapshot(), task, "", None, None))[-1]
                self.assertEqual(len(draft["citations"]), 6)
                self.assertIn("毛利率可按财年对比", draft["report"])
                self.assertEqual(len(server.calls), 2)
                self.assertEqual(
                    server.calls[0][2]["tools"][0]["function"]["name"], "Plan"
                )
                self.assertNotIn("test-only", str(draft))
        finally:
            server.shutdown()
            server.server_close()

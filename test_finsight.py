import json
import threading
import unittest
from http.client import HTTPConnection
from unittest.mock import patch

import agent
import app
import finance

DB = finance.snapshot()
REQ = {
    "symbols": ["AAPL", "MSFT"],
    "year": 2025,
    "metric": "revenue",
    "question": "对比苹果和微软毛利率",
}


class TestFinance(unittest.TestCase):
    def test_facts(self):
        for symbol, records in DB.items():
            for y, r in records.items():
                self.assertTrue(r["end"].startswith(y))
                self.assertIn(str(finance.SYMBOLS[symbol][0]), r["url"])
                self.assertTrue(r["url"].startswith("https://www.sec.gov/Archives/"))
                self.assertGreater(r["revenue"], 0)
                if "cost" in r and "GrossProfit" in r["tags"].values():
                    self.assertEqual(r["revenue"] - r["cost"], r["gross"])

    def test_apple(self):
        a = finance.rows(DB, ["AAPL"], 2025)[0]
        self.assertEqual(a["revenue"], 416161000000)
        self.assertEqual(a["income"], 112010000000)
        self.assertEqual(a["growth"], 6.43)
        self.assertEqual(a["margin"], 46.91)

    def test_absent(self):
        self.assertIsNone(finance.rows(DB, ["AMZN"], 2025)[0]["intensity"])
        self.assertIsNone(finance.rows(DB, ["AAPL"], 2019)[0]["growth"])
        self.assertEqual(finance.rows(DB, ["AAPL"], 2099), [])

    def test_filing(self):
        def fact(n):
            return {
                "units": {
                    "USD": [
                        {
                            "val": n,
                            "start": "2024-01-01",
                            "end": "2024-12-31",
                            "fy": 2024,
                            "fp": "FY",
                            "form": "10-K",
                            "filed": "2025-02-01",
                            "accn": "demo",
                        },
                        {
                            "val": n,
                            "start": "2023-01-01",
                            "end": "2023-12-31",
                            "fy": 2023,
                            "fp": "FY",
                            "form": "10-K",
                            "filed": "2024-02-01",
                            "accn": "demo2",
                        },
                    ]
                }
            }

        facts = {
            "Revenues": fact(100),
            "NetIncomeLoss": fact(-5),
            "CostOfRevenue": fact(75),
        }
        data = {"cik": 320193, "facts": {"us-gaap": facts}}
        result = finance.extract("AAPL", data)
        self.assertEqual(result["2024"]["gross"], 25)
        with self.assertRaises(ValueError):
            finance.extract("AMD", data)

    def test_rank(self):
        a = agent.answer(DB, REQ)
        self.assertEqual(a["metric"], "margin")
        self.assertIn("MSFT", a["text"].splitlines()[1])

    def test_trend(self):
        a = agent.answer(DB, dict(REQ, question="加入英伟达，近三年净利率趋势"))
        self.assertIn("2023", a["text"])
        self.assertEqual(a["symbols"], ["AAPL", "MSFT", "NVDA"])
        self.assertEqual(a["metric"], "net")

    def test_report(self):
        a = agent.answer(DB, dict(REQ, question="生成全部公司简报"))
        self.assertEqual(len(a["symbols"]), 8)
        self.assertIn("净利润", a["text"])

    def test_invalid(self):
        for change in [
            {"symbols": ["XXX"]},
            {"year": 2000},
            {"metric": "fake"},
            {"question": "预测股价"},
        ]:
            with self.assertRaises(ValueError):
                agent.answer(DB, dict(REQ, **change))

    def test_model(self):
        def mock(opts, msgs, tools):
            if tools:
                self.assertEqual(len(tools), 3)
                return {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "x",
                            "function": {
                                "name": "rank",
                                "arguments": json.dumps(
                                    {
                                        "symbols": ["AMD"],
                                        "year": 2025,
                                        "metric": "income",
                                    }
                                ),
                            },
                        }
                    ],
                }
            self.assertIn("43.35", msgs[-2]["content"])
            return {"content": "已核对"}

        r = agent.answer(DB, dict(REQ, provider="openai"), mock)
        self.assertEqual(r["summary"], "已核对")

    def test_untrusted_response(self):
        for calls in [
            [],
            [{"id": "x", "function": {"name": "shell", "arguments": "{}"}}],
        ]:
            with self.assertRaises(ValueError):
                agent.answer(
                    DB,
                    dict(REQ, provider="deepseek"),
                    lambda *a, calls=calls: {"tool_calls": calls},
                )

    def test_missing_key(self):
        with patch.dict("os.environ", {}, clear=True), self.assertRaises(ValueError):
            agent.answer(DB, dict(REQ, provider="openai"))


class TestHTTP(unittest.TestCase):
    def test_local(self):
        server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            c = HTTPConnection("127.0.0.1", server.server_port, timeout=4)
            for path in ["/", "/api/data", "/style.css", "/ui.js"]:
                c.request("GET", path)
                r = c.getresponse()
                self.assertEqual(r.status, 200)
                r.read()
            for origin, code in [
                ("https://example.org", 403),
                ("http://127.0.0.1:" + str(server.server_port), 200),
            ]:
                c.request(
                    "POST",
                    "/api/ask",
                    json.dumps(REQ),
                    {"Content-Type": "application/json", "Origin": origin},
                )
                r = c.getresponse()
                self.assertEqual(r.status, code)
                r.read()
            c.close()
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()

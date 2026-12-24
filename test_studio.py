import json
import sys
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pypdf import PdfWriter
from pypdf.generic import NameObject, DictionaryObject, DecodedStreamObject
import studio
import research
from finance import BASE, snapshot
from knowledge_base import Library
from retrieval import Index, CASES

REQ = dict(
    question="比较英伟达和 AMD 近三年毛利率趋势",
    symbols=["AMD"],
    year=2025,
    metric="margin",
)


class TestTools(unittest.TestCase):
    def test_pdf_page(self):
        with tempfile.TemporaryDirectory() as root:
            pdf = PdfWriter()
            pdf.add_blank_page(500, 500)
            page = pdf.add_blank_page(500, 500)
            font = DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }
            )
            page[NameObject("/Resources")] = DictionaryObject(
                {NameObject("/Font"): DictionaryObject({NameObject("/F"): font})}
            )
            stream = DecodedStreamObject()
            stream.set_data(b"BT /F 12 Tf 40 420 Td (datacenter accelerator) Tj ET")
            page[NameObject("/Contents")] = stream
            pdf.write(Path(root) / "sample.pdf")
            lib = Library(Path(root))
            try:
                hit = lib.search("accelerator")[0]
                self.assertEqual((hit["source"], hit["page"]), ("sample.pdf", 2))
            finally:
                lib.client.close()

    def test_embedding_adapter(self):
        import os

        def embed(url, json, **kwargs):
            self.assertEqual(url, "http://127.0.0.1:11434/api/embed")
            vectors = [
                [1.0, 0.0] if "毛利率" in t else [0.0, 1.0] for t in json["input"]
            ]
            return httpx.Response(
                200, request=httpx.Request("POST", url), json={"embeddings": vectors}
            )

        with (
            patch.dict(os.environ, {"FINSIGHT_EMBED_MODEL": "fixture"}),
            patch("knowledge_base.httpx.post", side_effect=embed),
        ):
            lib = Library(None)
            try:
                self.assertIn("毛利率", lib.search("毛利率")[0]["text"])
            finally:
                lib.client.close()

    def test_guard(self):
        db = snapshot()
        p = dict(REQ, action="trend")
        facts, _ = research.analyst(db, p)
        facts[0]["value"] = "0%"
        with self.assertRaises(ValueError):
            research.auditor(db, facts, p)

    def test_retrieval(self):
        idx = Index()
        try:
            for s, y, q, key in CASES:
                self.assertEqual(idx.search(s, y, q)[0]["metric"], key)
            self.assertFalse(idx.search("AMD", 2019, "营收同比"))
            self.assertEqual(len(idx.search("AMD", 2025, "营收同比")[0]["sources"]), 2)
        finally:
            idx.client.close()

    def test_retry(self):
        with (
            patch(
                "research.complete", side_effect=[TimeoutError(), {"content": "ok"}]
            ) as call,
            patch("research.time.sleep"),
        ):
            self.assertEqual(research.retry({}, [], None)["content"], "ok")
            self.assertEqual(call.call_count, 2)
        with patch("research.complete", side_effect=ValueError("HTTP 402")) as call:
            with self.assertRaises(ValueError):
                research.retry({}, [], None)
            self.assertEqual(call.call_count, 1)


class Studio(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        original = studio.DB
        self.addCleanup(setattr, studio, "DB", original)
        studio.DB = Path(tmp.name) / "reports.sqlite"
        self.c = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=studio.api), base_url="http://localhost"
        )
        self.addAsyncCleanup(self.c.aclose)

    async def submit(self, **kwargs):
        r = await self.c.post("/api/research", json={**REQ, **kwargs})
        self.assertEqual(r.status_code, 200, r.text)
        return [json.loads(line) for line in r.text.splitlines()][-1]

    async def test_approval(self):
        item = await self.submit(key="dummy-private-token")
        url = "/api/reports/" + item["id"]
        self.assertNotIn(b"dummy-private-token", studio.DB.read_bytes())
        self.assertIn("6 项", item["report"])
        self.assertEqual((await self.c.get(url + "/file")).status_code, 409)
        self.assertEqual(
            (await self.c.post(url + "/approved", json={})).status_code, 200
        )
        self.assertIn("sec.gov", (await self.c.get(url + "/file")).text)
        child = await self.submit(parent=item["id"], question="加上苹果，比较净利率")
        self.assertEqual(set(child["plan"]["symbols"]), {"NVDA", "AMD", "AAPL"})
        self.assertEqual(child["plan"]["metric"], "net")

    async def test_reject(self):
        url = "/api/reports/" + (await self.submit())["id"]
        self.assertEqual(
            (await self.c.post(url + "/rejected", json={})).status_code, 200
        )
        self.assertEqual(
            (await self.c.post(url + "/approved", json={})).status_code, 409
        )
        self.assertEqual((await self.c.get(url + "/file")).status_code, 409)

    async def test_failure(self):
        self.assertIn("error", await self.submit(question="查询股价"))
        self.assertEqual((await self.c.get("/api/reports")).json(), [])
        self.assertEqual((await self.c.post("/api/ask", json={})).status_code, 400)
        self.assertEqual(
            (
                await self.c.get("/", headers={"Origin": "https://example.org"})
            ).status_code,
            403,
        )

    async def test_model_rag(self):
        fn = dict(
            name="trend",
            arguments=json.dumps({k: v for k, v in REQ.items() if k != "question"}),
        )
        for text, expected in [
            ("仅作比较 [F1] [D1]", "仅作比较"),
            ("虚构 999 [F999]", "已省略"),
        ]:
            responses = [
                {"tool_calls": [dict(id="t", function=fn)]},
                {"content": "分析"},
                {"content": text},
            ]
            with patch("research.complete", side_effect=responses) as mock:
                item = await self.submit(provider="deepseek")
                self.assertIn(expected, item["report"])
                self.assertIn("documents", mock.call_args.args[1][-1]["content"])

    async def test_document_opt_in(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "sample.txt").write_text(
                "数据中心毛利率的样本口径详见附表", encoding="utf8"
            )
            with patch(
                "research.Library",
                side_effect=lambda *args: Library(None if args else Path(folder)),
            ):
                q = "AMD 数据中心毛利率"
                self.assertNotIn(
                    "sample.txt", (await self.submit(question=q))["report"]
                )
                item = await self.submit(question=q, include_files=True)
                self.assertIn("sample.txt", item["report"])
                self.assertEqual(len(item["citations"]), 1)

    async def test_mcp_stdio(self):
        params = StdioServerParameters(
            command=sys.executable, args=["-X", "utf8", str(BASE / "mcp_server.py")]
        )
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                names = {t.name for t in (await session.list_tools()).tools}
                calls = {
                    "lookup_metric": dict(ticker="NVDA", year=2025, query="毛利率"),
                    "search_notes": dict(query="营收同比"),
                    "draft_report": REQ,
                    "compare_companies": dict(symbols=["AMD"], year=2025),
                }
                self.assertEqual(names, set(calls))
                for name, params in calls.items():
                    result = await session.call_tool(name, params)
                    self.assertFalse(result.isError, str(result.content)[:160])
                    self.assertTrue(result.content)

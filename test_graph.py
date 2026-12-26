import asyncio
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

import agent
import jobs
import knowledge_base
import studio
from finance import snapshot
from planning import Plan, build_plan
from research import Task
from workflow import resume, run_graph


def sample(question="比较苹果和微软2023至2025年营收和毛利率", **kw):
    return Task(question=question, symbols=["AMD"], year=2025, metric="margin", **kw)


class GraphTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "reports.db"
        self.enterContext(patch.object(studio, "DB", self.db))
        self.enterContext(
            patch.object(knowledge_base, "CACHE", self.db.parent / "docs")
        )

    def test_scope(self):
        for name in ["腾讯", "ZZZZ", "海底捞"]:
            q = f"比较{name}和苹果2025年营收"
            with self.assertRaisesRegex(ValueError, "暂不支持"):
                agent.answer(snapshot(), sample(q).model_dump())
            with self.assertRaisesRegex(ValueError, "暂不支持"):
                build_plan(snapshot(), sample(q), "")

    def test_multi(self):
        p = build_plan(snapshot(), sample(), "")
        self.assertEqual(p["years"], [2023, 2024, 2025])
        self.assertEqual(set(p["metrics"]), {"margin", "revenue"})
        self.assertEqual(set(p["symbols"]), {"AAPL", "MSFT"})

    def test_resume_in_new_process(self):
        item = list(
            run_graph(snapshot(), sample(key="test-DONT-SAVE-abc"), "", "abc", self.db)
        )[-1]
        self.assertEqual(len(item["citations"]), 12)
        self.assertNotIn(
            b"test-DONT-SAVE-abc", self.db.with_suffix(".graph.sqlite").read_bytes()
        )
        subprocess.run(
            [
                sys.executable,
                "-c",
                "from pathlib import Path;from workflow import resume;import sys;resume(Path(sys.argv[1]),'abc','approved')",
                str(self.db),
            ],
            check=True,
            timeout=60,
        )
        with self.assertRaises(ValueError):
            resume(self.db, "abc", "rejected")

    def test_no_evidence(self):
        with self.assertRaisesRegex(ValueError, "文档证据"):
            list(
                run_graph(
                    snapshot(), sample("分析苹果毛利率变化原因"), "", "xyz", self.db
                )
            )

    def test_reuse(self):
        lib = knowledge_base.Library(None)
        with patch("knowledge_base.chunks", side_effect=AssertionError):
            self.assertEqual(
                lib.search("营收"), knowledge_base.Library(None).search("营收")
            )

    def test_omission(self):
        with patch("planning.chat") as model:
            model.return_value.with_structured_output.return_value.invoke.return_value = Plan(
                symbols=["AAPL"],
                years=[2023, 2024, 2025],
                metrics=["margin", "revenue"],
                action="rank",
                clarification="",
                unsupported=[],
            )
            with self.assertRaisesRegex(ValueError, "遗漏"):
                build_plan(snapshot(), sample(provider="deepseek"), "")

    def test_worker(self):
        task = sample()
        a = jobs.enqueue(self.db, task)["id"]
        b = jobs.enqueue(self.db, task)["id"]
        jobs.status(self.db, a, True)
        asyncio.run(jobs.consume(self.db, studio.db))
        self.assertEqual(jobs.status(self.db, a)["status"], "cancelled")
        self.assertEqual(jobs.status(self.db, b)["status"], "done")
        self.assertEqual(studio.decide(b, "approved")["status"], "approved")

    def test_auth(self):
        async def test():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=studio.api),
                base_url="http://localhost",
            ) as c:
                self.assertEqual((await c.get("/")).status_code, 401)
                self.assertEqual(
                    (await c.get("/", auth=("research", "fixture"))).status_code, 200
                )

        with patch.dict(os.environ, FINSIGHT_PASSWORD="fixture"):
            asyncio.run(test())

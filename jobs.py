"""Durable, single-host job spool. SQLite owns the lease. Redis is an optional wake-up."""

import asyncio
import json
import os
import sqlite3
import time
import uuid
from contextlib import closing

from fastapi import HTTPException

import app
from research import Task, pipeline


def connect(path):
    path.parent.mkdir(exist_ok=True, parents=True)
    con = sqlite3.connect(path, timeout=10)
    con.execute("""CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY, state TEXT, task TEXT, step TEXT,
        lease REAL, attempts INTEGER, run_id TEXT)""")
    return con


def notification():
    if url := os.getenv("FINSIGHT_REDIS"):
        import redis

        return redis.Redis.from_url(url, socket_timeout=8, socket_connect_timeout=2)


def enqueue(db, task):
    if task.key.get_secret_value() or task.parent:
        raise HTTPException(400, "后台任务只接受服务端密钥和独立研究问题")
    job = uuid.uuid4().hex
    with closing(connect(db)) as c, c:
        c.execute(
            "INSERT INTO jobs VALUES(?,?,?,?,?,?,?)",
            (
                job,
                "queued",
                task.model_dump_json(exclude={"key"}),
                "排队中",
                0,
                0,
                None,
            ),
        )
    try:
        if r := notification():
            r.lpush("finsight:ready", "1")
            r.ltrim("finsight:ready", 0, 99)
    except Exception:
        pass  # The worker also polls the durable queue.
    return {"id": job, "status": "queued"}


def status(db, job, cancel=False):
    with closing(connect(db)) as c, c:
        if cancel:
            c.execute(
                """UPDATE jobs SET state='cancelled',step='已取消'
                         WHERE id=? AND state IN ('queued','running')""",
                (job,),
            )
        row = c.execute(
            "SELECT state,step,attempts FROM jobs WHERE id=?", (job,)
        ).fetchone()
    if not row:
        raise HTTPException(404, "未找到任务")
    return dict(id=job, status=row[0], step=row[1], attempts=row[2])


async def consume(db, open_reports):
    now = time.time()
    uid = uuid.uuid4().hex
    with closing(connect(db)) as c, c:
        c.execute("BEGIN IMMEDIATE")
        c.execute(
            """UPDATE jobs SET state='failed',step='已超过恢复次数'
                     WHERE state='running' AND lease<? AND attempts>=3""",
            (now,),
        )
        row = c.execute(
            """SELECT id,task FROM jobs WHERE state='queued'
            OR (state='running' AND lease<?) ORDER BY rowid LIMIT 1""",
            (now,),
        ).fetchone()
        if not row:
            return False
        job, raw = row
        c.execute(
            """UPDATE jobs SET state='running',lease=?,attempts=attempts+1,run_id=?
                     WHERE id=?""",
            (now + 300, uid, job),
        )
    try:
        task = Task.model_validate_json(raw)
        data = app.data.copy()
        for sym in data:
            path = app.CACHE / (sym + ".json")
            if path.exists():
                data[sym] = json.loads(path.read_text(encoding="utf8"))
        async with asyncio.timeout(240):
            async for item in pipeline(data, task, uid=uid, db=db):
                with closing(open_reports()) as c, c:
                    if not c.execute(
                        """UPDATE jobs SET step=? WHERE id=? AND run_id=?
                                     AND state='running'""",
                        (item["step"], job, uid),
                    ).rowcount:
                        return True
                    if "report" in item:
                        item["run_id"] = uid
                        c.execute(
                            "INSERT INTO reports VALUES(?,?,?)",
                            (job, "pending", json.dumps(item, ensure_ascii=False)),
                        )
                        c.execute("UPDATE jobs SET state='done' WHERE id=?", (job,))
    except Exception as exc:
        with closing(connect(db)) as c, c:
            c.execute(
                """UPDATE jobs SET state='failed',step=? WHERE id=? AND run_id=?
                         AND state='running'""",
                ("研究失败 " + type(exc).__name__, job, uid),
            )
    return True


async def worker():
    import studio

    while True:
        if not await consume(studio.DB, studio.db):
            try:
                if r := notification():
                    await asyncio.to_thread(r.brpop, "finsight:ready", 5)
                    continue
            except Exception:
                pass
            await asyncio.sleep(2)


if __name__ == "__main__":
    asyncio.run(worker())

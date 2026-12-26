"""Local single-user FastAPI service."""

import asyncio
import base64
import json
import logging
import os
import secrets
import sqlite3
import threading
import uuid
import webbrowser
from contextlib import closing

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    StreamingResponse,
)

import app
import jobs
from agent import answer
from finance import BASE, SYMBOLS
from research import Task, pipeline

api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
DB = app.CACHE / "reports.sqlite3"
logger = logging.getLogger("uvicorn.error")
slots = asyncio.Semaphore(2)


def db():
    DB.parent.mkdir(exist_ok=True)
    c = sqlite3.connect(DB)
    c.execute(
        "CREATE TABLE IF NOT EXISTS reports(id TEXT PRIMARY KEY,status TEXT,payload TEXT)"
    )
    c.execute("""CREATE TABLE IF NOT EXISTS approvals(
        id TEXT PRIMARY KEY, decision TEXT, actor TEXT, decided_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    return c


def load(id):
    with closing(db()) as c:
        r = c.execute("SELECT status,payload FROM reports WHERE id=?", (id,)).fetchone()
    if not r:
        raise HTTPException(404, "未找到研究记录")
    return dict(id=id, status=r[0], **json.loads(r[1]))


@api.middleware("http")
async def local(request: Request, call_next):
    h = request.headers
    host = h.get("host", "")
    if (
        host.split(":")[0] not in ("localhost", "127.0.0.1")
        or h.get("origin", "http://" + host) != "http://" + host
    ):
        return PlainTextResponse("Forbidden", 403)
    if request.method != "GET" and (
        h.get("content-type", "").split(";")[0] != "application/json"
        or not h.get("content-length", "").isdigit()
        or int(h["content-length"]) > 32768
    ):
        return PlainTextResponse("Invalid body", 400)
    password = os.getenv("FINSIGHT_PASSWORD")
    if password:
        expected = b"Basic " + base64.b64encode(("research:" + password).encode())
        if not secrets.compare_digest(h.get("authorization", "").encode(), expected):
            return PlainTextResponse(
                "Authentication required",
                401,
                headers={"WWW-Authenticate": 'Basic realm="FinSight"'},
            )
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
    )
    return response


@api.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return PlainTextResponse("请检查请求字段", 422)


@api.get("/")
def home():
    return HTMLResponse(
        (BASE / "index.html")
        .read_text(encoding="utf8")
        .replace(
            "</head>",
            '<script defer src="/studio.js"></script><link rel="stylesheet" href="/studio.css"></head>',
        )
    )


@api.get("/api/data")
def dashboard():
    return app.dashboard()


@api.get("/api/status")
def status():
    return {"verified": sorted(app.tested)}


@api.post("/api/ask")
def ask(body: dict):
    try:
        out = answer(app.data.copy(), body)
        if out["provider"] != "offline" and out["summary"]:
            app.tested.add(out["provider"])
        return out
    except ValueError as e:
        return JSONResponse({"error": str(e)[:150]}, status_code=400)
    except Exception:
        return JSONResponse(
            {"error": "模型服务无法连接或返回格式有误"}, status_code=400
        )


@api.post("/api/refresh")
def refresh(body: dict):
    try:
        app.refresh(body["symbol"])
        return app.dashboard()
    except ValueError as e:
        return JSONResponse({"error": str(e)[:150]}, status_code=400)
    except Exception:
        return JSONResponse({"error": "刷新失败，保留原快照"}, status_code=400)


@api.get("/api/reports")
def history():
    with closing(db()) as c:
        return [
            dict(id=i, status=s, title=json.loads(p)["title"])
            for i, s, p in c.execute(
                "SELECT * FROM reports ORDER BY rowid DESC LIMIT 50"
            )
        ]


@api.get("/api/reports/{id}")
def detail(id: str):
    return load(id)


@api.post("/api/reports/{id}/{decision}")
def decide(id: str, decision: str):
    if decision not in {"approved", "rejected"}:
        raise HTTPException(400)
    with closing(db()) as c, c:
        from workflow import resume

        c.execute("BEGIN IMMEDIATE")
        current = c.execute(
            "SELECT status,payload FROM reports WHERE id=?", (id,)
        ).fetchone()
        if not current or current[0] != "pending":
            raise HTTPException(409)
        try:
            resume(DB, json.loads(current[1]).get("run_id", id), decision)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if not c.execute(
            "UPDATE reports SET status=? WHERE id=? AND status='pending'",
            (decision, id),
        ).rowcount:
            raise HTTPException(409)
        c.execute(
            "INSERT INTO approvals(id,decision,actor) VALUES(?,?,?)",
            (id, decision, "research" if os.getenv("FINSIGHT_PASSWORD") else "local"),
        )
    return load(id)


@api.get("/api/reports/{id}/file")
def download(id: str):
    item = load(id)
    if item["status"] != "approved":
        raise HTTPException(409)
    return PlainTextResponse(
        item["report"],
        headers={"Content-Disposition": f'attachment; filename="FinSight-{id[:8]}.md"'},
    )


@api.post("/api/research")
async def run(task: Task):
    context = ""
    if task.parent:
        last = load(task.parent)
        if last["status"] != "approved":
            raise HTTPException(409)
        for key in ("symbols", "year", "metric"):
            setattr(task, key, last["plan"][key])
        context = last["question"]

    async def events():
        async with slots:
            try:
                async with asyncio.timeout(240):
                    uid = uuid.uuid4().hex
                    async for item in pipeline(
                        app.data.copy(), task, context, uid=uid, db=DB
                    ):
                        if "report" in item:
                            with closing(db()) as c, c:
                                c.execute(
                                    "INSERT INTO reports VALUES(?,?,?)",
                                    (
                                        uid,
                                        "pending",
                                        json.dumps(item, ensure_ascii=False),
                                    ),
                                )
                            item.update(id=uid, status="pending")
                        logger.info("research %s", item["step"])
                        yield json.dumps(item, ensure_ascii=False) + "\n"
            except Exception as e:
                logger.warning("research failed %s", type(e).__name__)
                error = (
                    str(e)[:130]
                    if isinstance(e, ValueError)
                    and not isinstance(e, json.JSONDecodeError)
                    else "研究中断，请检查文档、模型连接或超时设置"
                )
                yield json.dumps({"error": error}, ensure_ascii=False) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson")


@api.post("/api/jobs", status_code=202)
def enqueue(task: Task):
    return jobs.enqueue(DB, task)


@api.get("/api/jobs/{job}")
def job_status(job: str):
    return jobs.status(DB, job)


@api.post("/api/jobs/{job}/cancel")
def cancel(job: str):
    return jobs.status(DB, job, True)


@api.get("/{asset}")
def static(asset: str):
    if asset not in ("ui.js", "style.css", "studio.js", "studio.css"):
        raise HTTPException(404)
    return FileResponse(
        BASE / asset,
        media_type="text/javascript" if asset.endswith(".js") else "text/css",
    )


if __name__ == "__main__":
    import sys

    import uvicorn

    for s in SYMBOLS:
        path = app.CACHE / (s + ".json")
        if path.exists():
            saved = json.loads(path.read_text(encoding="utf8"))
            if max(saved) >= max(app.data[s]):
                app.data[s] = saved
    port = int(os.environ.get("FINSIGHT_PORT", "8776"))
    if "--open" in sys.argv:
        threading.Timer(1.5, webbrowser.open, args=[f"http://127.0.0.1:{port}"]).start()
    uvicorn.run(api, host="127.0.0.1", port=port)

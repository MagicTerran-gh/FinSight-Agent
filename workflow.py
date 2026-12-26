"""Bounded research graph. Credentials stay in closures, outside the checkpoint."""

import logging
import os
import time
import uuid
from contextlib import contextmanager
from typing import TypedDict

from langchain.tools import tool
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

import research
from planning import build_plan

log = logging.getLogger("uvicorn.error")


class State(TypedDict, total=False):
    question: str
    plan: dict
    facts: list[dict]
    docs: list[dict]
    missing: list[str]
    rank: list[str]
    feedback: str
    retries: int
    draft: dict
    decision: str


@contextmanager
def store(db):
    if db is None:
        from langgraph.checkpoint.memory import InMemorySaver

        yield InMemorySaver()
    elif dsn := os.getenv("FINSIGHT_POSTGRES"):
        from langgraph.checkpoint.postgres import PostgresSaver

        with PostgresSaver.from_conn_string(dsn) as saver:
            saver.setup()
            yield saver
    else:
        db.parent.mkdir(exist_ok=True, parents=True)
        with SqliteSaver.from_conn_string(
            str(db.with_suffix(".graph.sqlite"))
        ) as saver:
            yield saver


def approval(state):
    decision = interrupt({"title": state["draft"]["title"]})
    if decision not in ("approved", "rejected"):
        raise ValueError("审批决定无效")
    return {"decision": decision}


def build(saver, data=None, task=None, history=""):
    @tool
    def financial_lookup(plan: dict) -> dict:
        """按核准计划批量查询年度指标，每条记录保留 SEC 来源。"""
        facts, missing = research.analyst(data, plan)
        return {"facts": facts, "missing": missing}

    @tool
    def document_search(query: str, metric: str) -> list[dict]:
        """检索会计口径以及用户授权的本地文档。"""
        return research.researcher(query, metric, task.include_files)

    def planner(state):
        p = build_plan(data, task, history, state.get("feedback", ""))
        if state.get("feedback"):
            for key in ("years", "symbols", "metrics"):
                if set(p[key]) != set(state["plan"][key]):
                    raise ValueError("补充规划改变了研究范围，请重新确认")
        return {"plan": p}

    def finance(state):
        return financial_lookup.invoke({"plan": state["plan"]})

    def evidence(state):
        return {
            "docs": document_search.invoke(
                {"query": task.question, "metric": state["plan"]["metric"]}
            )
        }

    def audit(state):
        plan = state["plan"]
        rank = research.auditor(data, state["facts"], plan)
        expected = {
            (s, y, m)
            for s in plan["symbols"]
            for y in plan["years"]
            for m in plan["metrics"]
        }
        actual = {(r["ticker"], r["year"], r["metric"]) for r in state["facts"]}
        if (
            actual - expected
            or len(actual) != len(state["facts"])
            or len(expected - actual) != len(state["missing"])
        ):
            raise ValueError("财务记录与计划不一致")
        return {"rank": rank}

    def review(state):
        missing = state["missing"]
        needs_docs = any(
            w in task.question for w in ("风险因素", "原因", "管理层", "解释差异")
        )
        covered = any(d["source"] != "FinSight 指标说明" for d in state["docs"])
        if needs_docs and not covered:
            raise ValueError(
                "缺少相关文档证据，请将年报放入 knowledge 并勾选本地检索，或只查询财务指标"
            )
        if missing and task.provider != "offline" and not state.get("retries"):
            return {
                "feedback": "以下项目未披露，请核对财年和指标，保持原问题范围："
                + "、".join(missing),
                "retries": 1,
            }
        return {"feedback": ""}

    def write(state):
        p = state["plan"]
        facts = state["facts"]
        title, report = research.writer(
            task, p, facts, state["missing"], state["docs"], state["rank"]
        )
        return {
            "draft": dict(
                title=title,
                report=report,
                question=task.question,
                parent=task.parent,
                provider=task.provider,
                plan={k: v for k, v in p.items() if k != "summary"},
                sources=list(dict.fromkeys(u for f in facts for u in f["sources"])),
                citations=[f["sources"] for f in facts],
            )
        }

    graph = StateGraph(State)
    for name, fn in {
        "planner": planner,
        "finance": finance,
        "evidence": evidence,
        "audit": audit,
        "review": review,
        "writer": write,
        "approval": approval,
    }.items():
        graph.add_node(name, fn)
    graph.add_edge(START, "planner")
    graph.add_edge("planner", "finance")
    graph.add_edge("planner", "evidence")
    graph.add_edge(["finance", "evidence"], "audit")
    graph.add_edge("audit", "review")
    graph.add_conditional_edges(
        "review",
        lambda s: "planner" if s["feedback"] else "writer",
        ["planner", "writer"],
    )
    graph.add_edge("writer", "approval")
    graph.add_edge("approval", END)
    return graph.compile(checkpointer=saver)


def config(uid):
    return {"configurable": {"thread_id": uid}, "recursion_limit": 18}


def run_graph(data, task, history, uid, db):
    uid = uid or uuid.uuid4().hex
    cfg = config(uid)
    started = time.monotonic()
    yield {"step": "规划公司、指标与财年"}
    with store(db) as saver:
        graph = build(saver, data, task, history)
        for update in graph.stream(
            {"question": task.question}, cfg, stream_mode="updates"
        ):
            for node, delta in update.items():
                ms = round((time.monotonic() - started) * 1000)
                log.info("run=%s node=%s elapsed_ms=%s", uid, node, ms)
                if node == "planner":
                    p = delta["plan"]
                    yield {"step": "并行查询 SQL 与文档", "plan": p}
                elif node == "audit":
                    yield {"step": "已核对财务数据与来源"}
                elif node == "review":
                    yield {
                        "step": "检查缺失项并重新规划"
                        if delta["feedback"]
                        else "生成带引用的研究草稿"
                    }
        saved = graph.get_state(cfg)
        if saved.next != ("approval",):
            raise ValueError("工作流未到达审批节点")
        yield {"step": "待人工确认", "elapsed_ms": ms, **saved.values["draft"]}


def resume(db, uid, decision):
    with store(db) as saver:
        graph = build(saver)
        cfg = config(uid)
        current = graph.get_state(cfg)
        if current.values.get("decision") == decision:
            return
        if current.next != ("approval",):
            raise ValueError("审批检查点不可用")
        result = graph.invoke(Command(resume=decision), cfg)
        if result.get("decision") != decision:
            raise ValueError("审批未完成")

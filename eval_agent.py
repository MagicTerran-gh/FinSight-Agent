"""Offline regression harness for the original FinSight rule-based planner."""

import json
from pathlib import Path
from time import perf_counter

import agent
from finance import snapshot

cases = [
    ("比较英伟达和AMD的毛利率走势", "trend", ["NVDA", "AMD"], 2025, "margin"),
    ("加上苹果，比较净利率", "rank", ["NVDA", "AMD", "AAPL"], 2025, "net"),
    ("去掉AMD，生成2024年简报", "report", ["NVDA", "AAPL"], 2024, "net"),
    ("微软2025年营收同比", "rank", ["MSFT"], 2025, "growth"),
    ("查看特斯拉近三年研发费用", "trend", ["TSLA"], 2025, "rd"),
    ("总结苹果2024年净利润", "report", ["AAPL"], 2024, "income"),
    ("AMD 2025年营收", "rank", ["AMD"], 2025, "revenue"),
    ("研发投入占比走势", "trend", ["AMD"], 2025, "intensity"),
    ("预测股价", None, [], 0, ""),
    ("查询季度营收", None, [], 0, ""),
    ("去掉AMD", None, [], 0, ""),
    (" ", None, [], 0, ""),
]


def run():
    state = dict(symbols=["NVDA"], year=2025, metric="revenue")
    db = snapshot()
    records = []
    for q, action, syms, year, metric in cases:
        start = perf_counter()
        before = state.copy()
        try:
            r = agent.answer(db, dict(**state, question=q, provider="offline"))
            state = {k: r[k] for k in state}
            ok = (
                r["action"] == action
                and set(state["symbols"]) == set(syms)
                and state["metric"] == metric
                and state["year"] == year
            )
            result = r["action"]
        except ValueError as err:
            ok = action is None
            result = str(err)
        records.append(
            dict(
                query=q,
                before=before,
                after=state,
                result=result,
                passed=ok,
                ms=round(1000 * (perf_counter() - start), 3),
            )
        )
    Path("trace.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print("Offline rules:", sum(r["passed"] for r in records), "/", len(records))
    for r in records:
        if not r["passed"]:
            print(r)
    if not all(r["passed"] for r in records):
        raise SystemExit(1)


if __name__ == "__main__":
    run()

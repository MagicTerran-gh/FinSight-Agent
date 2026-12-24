"""Read-only stdio tools. No implicit access to private PDFs or API keys."""

from mcp.server.fastmcp import FastMCP
from finance import snapshot
from agent import execute
from retrieval import Index
from research import Task, pipeline
from knowledge_base import Library

server = FastMCP("FinSight")


@server.tool()
def lookup_metric(ticker: str, year: int, query: str) -> list[dict]:
    """Find a Chinese metric such as 营收 or 毛利率 with SEC sources by ticker and fiscal year."""
    index = Index()
    try:
        return index.search(ticker, year, query)
    finally:
        index.client.close()


@server.tool()
def compare_companies(
    symbols: list[str], year: int, metric: str = "margin", action: str = "rank"
) -> str:
    """Compare SEC values. action: rank, trend, report. metric: revenue, income, margin, growth, net, rd, intensity."""
    return execute(snapshot(), action, dict(symbols=symbols, year=year, metric=metric))


@server.tool()
def search_notes(query: str) -> list[dict]:
    """Search built-in Chinese accounting notes, excluding private files."""
    lib = Library(None)
    try:
        return lib.search(query)
    finally:
        lib.client.close()


@server.tool()
async def draft_report(
    question: str, symbols: list[str], year: int, metric: str = "revenue"
) -> str:
    """Draft a Chinese comparison from the bundled SEC snapshot offline, without saving or approving it."""
    task = Task(question=question, symbols=symbols, year=year, metric=metric)
    async for item in pipeline(snapshot(), task):
        if "report" in item:
            return "未审批草稿\n" + item["report"]
    raise ValueError("No report")


if __name__ == "__main__":
    server.run(transport="stdio")

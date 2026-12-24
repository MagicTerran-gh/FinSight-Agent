"""Local SEC metric retrieval lab. No cloud credentials or LLM required."""

from collections import Counter
import argparse
import json
import re
import math
from qdrant_client import QdrantClient, models
from finance import snapshot, rows, SYMBOLS, METRICS, display

ALIASES = dict(
    revenue="营业收入 销售额 营业额",
    income="净收益 净赚",
    margin="销售毛利率 毛利润率",
    net="销售净利率 净利润率",
    growth="营收增速 营业收入同比 收入增长率",
    rd="研发开支 研发支出",
    intensity="研发投入占比 研发强度",
)


def terms(text):
    text = re.sub(r"[^a-z0-9一-龥]", "", text.lower())
    return Counter(list(text) + [text[i : i + 2] for i in range(len(text) - 1)])


def corpus(data=None):
    data = data or snapshot()
    for ticker, years in data.items():
        for fy in sorted(years):
            r = rows(data, [ticker], int(fy))[0]
            for key, label in METRICS.items():
                if r.get(key) is None:
                    continue
                refs = [r["url"]]
                if key == "growth":
                    refs.append(years[str(int(fy) - 1)]["url"])
                yield dict(
                    ticker=ticker,
                    year=int(fy),
                    metric=key,
                    label=label,
                    text=f"{ticker} {SYMBOLS[ticker][1]} {fy} {label}",
                    value=display(key, r[key]),
                    end=r["end"],
                    sources=refs,
                )


class Index:
    def __init__(self, data=None):
        self.docs = list(corpus(data))
        counts = Counter(t for d in self.docs for t in terms(d["text"]))
        self.weights = {
            t: 1 + math.log((1 + len(self.docs)) / (1 + n)) for t, n in counts.items()
        }
        self.client = QdrantClient(":memory:")
        self.client.create_collection(
            "facts",
            vectors_config=models.VectorParams(
                size=len(counts), distance=models.Distance.COSINE
            ),
        )
        self.client.upsert(
            "facts",
            points=[
                models.PointStruct(id=i, vector=self.vector(d["text"]), payload=d)
                for i, d in enumerate(self.docs)
            ],
        )

    def vector(self, text):
        freq = terms(text)
        return [freq[k] * v for k, v in self.weights.items()]

    def search(self, symbol, year, query, enhanced=True):
        if enhanced:
            # Longest first so 净利润率 is not parsed as 净利润.
            patterns = [
                (a, k) for k, v in ALIASES.items() for a in v.split() + [METRICS[k]]
            ]
            for a, k in sorted(patterns, key=lambda pair: -len(pair[0])):
                if a in query:
                    query = METRICS[k]
                    break
            else:
                return []
        filters = models.Filter(
            must=[
                models.FieldCondition(key=k, match=models.MatchValue(value=v))
                for k, v in [("ticker", symbol.upper()), ("year", year)]
            ]
        )
        results = self.client.query_points(
            "facts", query=self.vector(query), query_filter=filters, limit=3
        ).points
        return [
            p.payload for p in results if not enhanced or p.payload["label"] == query
        ]


CASES = [
    ("NVDA", 2025, "营业收入", "revenue"),
    ("AMD", 2024, "收入增长率", "growth"),
    ("MSFT", 2025, "研发开支", "rd"),
    ("AAPL", 2023, "净利润率", "net"),
    ("TSLA", 2024, "毛利润率", "margin"),
    ("META", 2025, "研发投入占比", "intensity"),
    ("NVDA", 2024, "净收益", "income"),
    ("AMD", 2025, "净利率", "net"),
    ("AAPL", 2025, "营收同比", "growth"),
    ("NVDA", 2025, "毛利率", "margin"),
    ("AMD", 2025, "营收", "revenue"),
    ("MSFT", 2024, "净利润", "income"),
]


def evaluate(index):
    print("Indexed:", len(index.docs))
    for mode in (False, True):
        hits = 0
        for sym, year, q, answer in CASES:
            result = index.search(sym, year, q, mode)
            ok = bool(result and result[0]["metric"] == answer)
            hits += int(ok)
            if not ok:
                print("Miss:", sym, year, q, result[0]["label"] if result else "-")
        print(
            "Alias + exact guard" if mode else "TF-IDF only",
            "Top-1:",
            hits,
            "/",
            len(CASES),
        )
    for args in [
        ("AMD", 2019, "营收同比"),
        ("NVDA", 2025, "股价"),
        ("ZZZ", 2025, "营收"),
        ("AMD", 2099, "毛利率"),
    ]:
        assert not index.search(*args), args
    print("Abstention checks: 4/4")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--query", nargs=3, metavar=("TICKER", "YEAR", "METRIC"))
    args = p.parse_args()
    index = Index()
    try:
        if args.query:
            s, y, q = args.query
            print(json.dumps(index.search(s, int(y), q), ensure_ascii=False, indent=2))
        else:
            evaluate(index)
    finally:
        index.client.close()

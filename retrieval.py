"""Local SEC metric retrieval lab. No cloud credentials or LLM required."""

import argparse
import hashlib
import json
import os
import re
import sqlite3
from collections import Counter

from finance import BASE, METRICS, SYMBOLS, display, rows, snapshot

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
    """One immutable SQL dataset per financial snapshot. No similarity search for numbers."""

    def __init__(self, data=None):
        data = data or snapshot()
        self.version = hashlib.sha256(
            json.dumps(data, sort_keys=True).encode()
        ).hexdigest()
        dsn = os.getenv("FINSIGHT_POSTGRES")
        self.mark = "%s" if dsn else "?"
        if dsn:
            import psycopg

            self.client = psycopg.connect(dsn, connect_timeout=5)
        else:
            folder = BASE / ".cache"
            folder.mkdir(exist_ok=True)
            self.client = sqlite3.connect(folder / "metrics.db", timeout=15)
        db = self.client
        db.execute("""CREATE TABLE IF NOT EXISTS metrics(
            version TEXT, ticker TEXT, year INTEGER, metric TEXT, payload TEXT,
            PRIMARY KEY(version,ticker,year,metric))""")
        if not db.execute(
            "SELECT 1 FROM metrics WHERE version=" + self.mark + " LIMIT 1",
            (self.version,),
        ).fetchone():
            with_cursor = db.cursor()
            with_cursor.executemany(
                "INSERT INTO metrics VALUES ("
                + ",".join([self.mark] * 5)
                + ") ON CONFLICT DO NOTHING",
                [
                    (
                        self.version,
                        d["ticker"],
                        d["year"],
                        d["metric"],
                        json.dumps(d, ensure_ascii=False),
                    )
                    for d in corpus(data)
                ],
            )
            with_cursor.close()
        db.commit()

    def search(self, symbol, year, query, enhanced=True):
        patterns = [
            (a, k) for k, v in ALIASES.items() for a in v.split() + [METRICS[k]]
        ]
        key = next(
            (
                k
                for a, k in sorted(patterns, key=lambda p: -len(p[0]))
                if a == query or (enhanced and a in query)
            ),
            None,
        )
        if key is None:
            return []
        sql = "SELECT payload FROM metrics WHERE version={} AND ticker={} AND year={} AND metric={}"
        row = self.client.execute(
            sql.format(*[self.mark] * 4), (self.version, symbol.upper(), year, key)
        ).fetchone()
        return [json.loads(row[0])] if row else []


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
    print(
        "Indexed:",
        index.client.execute(
            "SELECT COUNT(*) FROM metrics WHERE version=" + index.mark, (index.version,)
        ).fetchone()[0],
    )
    for mode in (False, True):
        hits = 0
        for sym, year, q, answer in CASES:
            result = index.search(sym, year, q, mode)
            ok = bool(result and result[0]["metric"] == answer)
            hits += int(ok)
            if not ok:
                print("Miss:", sym, year, q, result[0]["label"] if result else "-")
        print(
            "Aliases + SQL" if mode else "Exact SQL",
            "Top-1:",
            hits,
            "/",
            len(CASES),
        )
        if mode and hits != len(CASES):
            raise AssertionError("指标映射回归失败")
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

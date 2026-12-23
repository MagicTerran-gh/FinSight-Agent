"""Annual US-GAAP facts. No third-party runtime dependencies."""

import datetime as dt
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen

BASE = Path(__file__).parent
SYMBOLS = {
    "AAPL": (320193, "苹果"),
    "MSFT": (789019, "微软"),
    "NVDA": (1045810, "英伟达"),
    "AMD": (2488, "超威半导体"),
    "TSLA": (1318605, "特斯拉"),
    "GOOGL": (1652044, "谷歌"),
    "META": (1326801, "Meta"),
    "AMZN": (1018724, "亚马逊"),
}
TAGS = {
    "revenue": [
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
    ],
    "income": ["NetIncomeLoss"],
    "gross": ["GrossProfit"],
    "cost": ["CostOfRevenue", "CostOfGoodsAndServicesSold"],
    "rd": ["ResearchAndDevelopmentExpense"],
}
METRICS = {
    "revenue": "营收",
    "income": "净利润",
    "growth": "营收同比",
    "margin": "毛利率",
    "net": "净利率",
    "rd": "研发费用",
    "intensity": "研发费用率",
}
PERCENT = {"growth", "margin", "net", "intensity"}


def extract(symbol, data):
    cik = SYMBOLS[symbol][0]
    if int(data["cik"]) != cik:
        raise ValueError("CIK 不匹配")
    facts = data["facts"]["us-gaap"]
    groups = {}
    for field, tags in TAGS.items():
        for tag in tags:
            for f in facts.get(tag, {}).get("units", {}).get("USD", []):
                if f["form"] != "10-K" or f.get("fp") != "FY" or not f.get("start"):
                    continue
                start, end = map(dt.date.fromisoformat, (f["start"], f["end"]))
                if not 340 <= (end - start).days <= 380 or end.year < 2019:
                    continue
                # Keep the filing's own fiscal year, not the comparative columns.
                if f.get("fy") != end.year or f["filed"] > dt.date.today().isoformat():
                    continue
                key = (end.year, f["filed"], f["accn"], f["start"], f["end"])
                groups.setdefault(key, {}).setdefault(field, (f["val"], tag))
    result = {}
    for (year, filed, acc, start, end), fields in sorted(groups.items()):
        if not all(k in fields for k in ("revenue", "income")):
            continue
        values = {k: v[0] for k, v in fields.items()}
        if values["revenue"] <= 0:
            continue
        if "gross" not in values and "cost" in values:
            values["gross"] = values["revenue"] - values["cost"]
        result[str(year)] = dict(
            **values,
            tags={k: v[1] for k, v in fields.items()},
            start=start,
            end=end,
            filed=filed,
            accession=acc,
            url=f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{acc}-index.htm",
        )
    if len(result) < 2:
        raise ValueError("未取得可比年报")
    return result


def fetch(symbol):
    contact = os.getenv("SEC_USER_AGENT", "").strip()
    if not contact or "@" not in contact:
        raise ValueError("刷新前请在本机设置 SEC_USER_AGENT（应用名及联系邮箱）")
    url = (
        f"https://data.sec.gov/api/xbrl/companyfacts/CIK{SYMBOLS[symbol][0]:010d}.json"
    )
    with urlopen(Request(url, headers={"User-Agent": contact}), timeout=45) as response:
        return extract(symbol, json.load(response))


def snapshot():
    return json.loads((BASE / "facts.json").read_text(encoding="utf-8"))


def rows(data, symbols, year):
    result = []
    for s in symbols:
        f = data[s].get(str(year))
        if not f:
            continue
        rev = f["revenue"]
        prev = data[s].get(str(year - 1))
        r = dict(symbol=s, year=year, **f)
        for key, source in (
            ("net", "income"),
            ("margin", "gross"),
            ("intensity", "rd"),
        ):
            r[key] = round(f[source] * 100 / rev, 2) if source in f else None
        r["growth"] = (
            round(100 * (rev / prev["revenue"] - 1), 2)
            if prev and prev["revenue"] > 0
            else None
        )
        result.append(r)
    return result


def display(metric, x):
    if x is None:
        return "未披露或未提取"
    return f"{x:,.2f}%" if metric in PERCENT else f"{x / 1e8:,.2f} 亿美元"

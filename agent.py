"""Bounded tool calling with a deterministic, auditable fallback."""

import json
import os
import re

from finance import METRICS, SYMBOLS, display, rows

PROVIDERS = {
    "openai": (
        "https://api.openai.com/v1/chat/completions",
        "OPENAI_API_KEY",
        "gpt-4.1-mini",
    ),
    "deepseek": (
        "https://api.deepseek.com/chat/completions",
        "DEEPSEEK_API_KEY",
        "deepseek-flash",
    ),
    "ollama": ("http://127.0.0.1:11434/v1/chat/completions", None, "qwen3:4b"),
}
ALIASES = {
    "growth": "营收同比|收入同比|营收增长率|收入增长率|营收增速|同比|增速|营收增长|增长率",
    "margin": "毛利率",
    "net": "净利率|净利润率",
    "intensity": "研发投入占比|研发费用率|研发强度",
    "rd": "研发",
    "income": "净利润|盈利",
    "revenue": "营收|收入",
}
ACTIONS = {"rank": "按指标排名", "trend": "过去三个财年趋势", "report": "财务简报"}
SCHEMA = {
    "type": "object",
    "properties": {
        "symbols": {
            "type": "array",
            "items": {"type": "string", "enum": list(SYMBOLS)},
            "minItems": 1,
            "maxItems": 8,
        },
        "year": {"type": "integer", "minimum": 2019, "maximum": 2100},
        "metric": {"type": "string", "enum": list(METRICS)},
    },
    "additionalProperties": False,
    "required": ["symbols", "year", "metric"],
}
TOOLS = [
    {
        "type": "function",
        "function": {"name": k, "description": v, "parameters": SCHEMA},
    }
    for k, v in ACTIONS.items()
]


def validate(data, symbols, year, metric):
    if (
        not isinstance(symbols, list)
        or not 1 <= len(symbols) <= 8
        or any(not isinstance(s, str) or s not in data for s in symbols)
    ):
        raise ValueError("仅支持页面列出的公司")
    if type(year) != int or str(year) not in set().union(
        *(set(d) for d in data.values())
    ):
        raise ValueError("该财年无数据，请切换年份")
    if metric not in METRICS:
        raise ValueError("未知指标")
    return list(dict.fromkeys(symbols))


def plan(q, current, year, metric):
    found = [
        s
        for s, (_, cn) in SYMBOLS.items()
        if cn.lower() in q.lower() or re.search(r"\b" + s + r"\b", q.upper(), re.ASCII)
    ]
    if "全部" in q or "所有公司" in q:
        found = list(SYMBOLS)
    if re.search("加入|加上|增加|还要", q):
        found = list(dict.fromkeys(current + found))
    if re.search("移除|去掉", q):
        found = [s for s in current if s not in found]
        if not found:
            raise ValueError("至少保留一家公司")
    years = re.findall(r"20\d{2}", q)
    key = next((k for k, regex in ALIASES.items() if re.search(regex, q)), metric)
    action = (
        "report"
        if re.search("简报|报告|研报|总结", q)
        else "trend"
        if re.search("变化|趋势|三年|走势", q)
        else "rank"
    )
    return action, {
        "symbols": found or current,
        "year": int(years[-1]) if years else year,
        "metric": key,
    }


def execute(data, action, args):
    if action not in ACTIONS or set(args) != {"symbols", "year", "metric"}:
        raise ValueError("无效工具调用")
    s = validate(data, **args)
    y, m = args["year"], args["metric"]
    chosen = rows(data, s, y)
    ranked = sorted(
        [r for r in chosen if r.get(m) is not None], key=lambda r: r[m], reverse=True
    )
    if not ranked:
        raise ValueError("所选公司该年无可用指标，请切换年度或指标")
    lines = [f"FY{y} · {METRICS[m]} · {ACTIONS[action]}"]
    if action == "trend":
        for sym in s:
            values = []
            for t in range(max(y - 2, 2019), y + 1):
                r = rows(data, [sym], t)
                values.append(f"{t} " + (display(m, r[0].get(m)) if r else "—"))
            lines.append(sym + "  " + " → ".join(values))
    else:
        for r in ranked:
            line = f"{r['symbol']}  {display(m, r[m])}"
            if action == "report":
                extra = ("revenue", "income", "growth", "margin")
                line += (
                    "（"
                    + "，".join(
                        f"{METRICS[k]} {display(k, r.get(k))}" for k in extra if k != m
                    )
                    + "）"
                )
            lines.append(line)
    missing = [x for x in s if x not in [r["symbol"] for r in ranked]]
    if missing:
        lines.append("指标缺失或该财年未披露：" + "、".join(missing))
    return "\n".join(lines)


def chat(options):
    import httpx
    from langchain_openai import ChatOpenAI

    provider = options["provider"]
    url, var, default = PROVIDERS[provider]
    name = options.get("model") or default
    if provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(
            model=name,
            base_url="http://127.0.0.1:11434",
            client_kwargs={"timeout": 65, "trust_env": False},
            temperature=0,
        )
    key = options.get("key") or os.getenv(var)
    if not key:
        raise ValueError("请在模型设置中输入 API Key 或使用离线模式")
    return ChatOpenAI(
        model=name,
        api_key=key,
        base_url=url.removesuffix("/chat/completions"),
        http_client=httpx.Client(follow_redirects=False, trust_env=False),
        extra_body={"thinking": {"type": "disabled"}}
        if provider == "deepseek"
        else None,
        temperature=0,
        timeout=65,
        max_retries=2,
        use_responses_api=False,
    )


def complete(options, messages, tools):
    from langchain_core.messages import convert_to_openai_messages

    model = chat(options)
    if tools:
        kwargs = {"tool_choice": "required"} if options["provider"] == "openai" else {}
        model = model.bind_tools(tools, **kwargs)
    try:
        return convert_to_openai_messages([model.invoke(messages)])[0]
    except Exception as exc:
        raise ValueError("模型调用失败，请检查连接、密钥和模型工具支持") from exc


def check_scope(q):
    normalized = q
    for symbol, (_, name) in SYMBOLS.items():
        normalized = re.sub(symbol + "|" + name, " COMPANY ", normalized, flags=re.I)
    normalized = re.sub(r"\s+COMPANY\s+", "@", normalized)
    fragments = re.findall(
        r"(?:比较|对比|加入|加上|和|与|、)\s*([一-龥]{2,12}?)(?=和|与|、|的|20\d\d|近|营收|毛利率|净利率|$)",
        normalized,
    )
    unknown = [
        x
        for x in fragments
        if not re.search(
            "全部|所有|公司|指标|收入|营收|研发|利率|利润|增长|盈利|财年|走势|趋势|风险|报告|简报|财报|排名|同比|投入|变化|比较|解释|分析|数据|最高|差异|三年",
            x,
        )
    ]
    unknown += re.findall(
        r"腾讯|阿里巴巴|阿里云|百度|小米|华为|京东|美团|比亚迪|英特尔|台积电|三星|奈飞|茅台|拼多多|特斯拉能源|字节跳动",
        q,
    )
    words = re.findall(r"(?<![A-Za-z])[A-Z]{2,8}(?![A-Za-z])", q)
    unknown += [
        w
        for w in words
        if w not in SYMBOLS
        and w
        not in {
            "FY",
            "SEC",
            "AI",
            "USD",
            "GPU",
            "CPU",
            "PDF",
            "CEO",
            "GAAP",
            "EBIT",
            "RAG",
        }
    ]
    if unknown:
        raise ValueError(
            "暂不支持以下公司或术语，请调整范围：" + "、".join(dict.fromkeys(unknown))
        )


def answer(data, request, call=complete):
    q = request["question"].strip()
    if not 0 < len(q) <= 500:
        raise ValueError("请输入 1 至 500 字的问题")
    check_scope(q)
    current = {k: request[k] for k in ("symbols", "year", "metric")}
    validate(data, **current)
    provider = request.get("provider", "offline")
    if provider == "offline":
        if re.search("股价|估值|预测|买入|卖出|季度|现金流|负债", q):
            raise ValueError("本地版仅比较已披露年度财务指标，暂不支持该问题")
        action, args = plan(
            q,
            current=current["symbols"],
            year=current["year"],
            metric=current["metric"],
        )
        if (
            not any(
                x in q
                for x in (
                    "对比",
                    "比较",
                    "排名",
                    "报告",
                    "研报",
                    "趋势",
                    "简报",
                    "三年",
                    "最高",
                    "加上",
                    "加入",
                    "全部",
                    "所有公司",
                    "总结",
                    "走势",
                    "变化",
                    "去掉",
                    "移除",
                )
            )
            and args == current
            and not any(re.search(x, q) for x in ALIASES.values())
            and not re.search(r"20\d\d", q)
        ):
            raise ValueError("请指定公司或指标，例如「微软和苹果近三年毛利率趋势」")
        result = execute(data, action, args)
        return dict(**args, action=action, text=result, summary="", provider=provider)
    if provider not in PROVIDERS:
        raise ValueError("未知模型服务")
    context = {
        "当前选择": current,
        "可用公司": {k: v[1] for k, v in SYMBOLS.items()},
        "指标": METRICS,
        "对话": str(request.get("history", ""))[-1400:],
        "本轮问题": q,
    }
    messages = [
        {
            "role": "system",
            "content": "你是财务分析助手。仅调用一个工具。追问继承当前选择。只能使用提供的公司和年度财务指标，不能给出交易建议。",
        },
        {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
    ]
    msg = call(request, messages, TOOLS)
    calls = msg.get("tool_calls") or []
    if len(calls) != 1:
        raise ValueError(
            "模型未返回单个工具调用，请指定公司、指标和财年，或切换支持 tools 的模型"
        )
    tool = calls[0]
    action = tool["function"]["name"]
    args = json.loads(tool["function"]["arguments"])
    if not isinstance(args, dict):
        raise TypeError("模型参数无效")
    result = execute(data, action, args)
    messages.extend(
        [
            msg,
            {"role": "tool", "tool_call_id": tool["id"], "content": result},
            {
                "role": "user",
                "content": "只根据工具结果用中文概括一到两句，不重复数字，不猜测原因，不提供投资建议。",
            },
        ]
    )
    summary = call(request, messages, None).get("content", "")
    return dict(**args, action=action, text=result, summary=summary, provider=provider)

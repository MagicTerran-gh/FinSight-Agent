# FinSight Agent

**Compare SEC annual filings, ask follow-up questions and export source-linked financial reports.**

FinSight 是一款在本机运行的中文财报研究工具。选择公司和财年，或直接问“英伟达和 AMD 近三年毛利率趋势”。接着输入“加入苹果，比较净利率”，图表、明细表和研究助手会使用同一组筛选条件。

[示例研报](NVDA-AMD.md) · [下载示例 CSV](NVDA-AMD.csv) · [SEC 数据文档](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) · [DeepSeek 工具调用](https://api-docs.deepseek.com/guides/function_calling)

## 快速启动

需要 Python 3.10+，运行和测试只使用标准库。Windows 可双击 `start.cmd`。也可在项目目录运行：

```sh
python app.py --open
```

浏览器访问 http://127.0.0.1:8765 。端口冲突时可运行 `python app.py --port 9000 --open`。按 Ctrl+C 退出。仅供单用户本地使用，请勿直接映射到公网。

### 试用流程

1. 先保留默认财年，点击“英伟达和 AMD 近三年毛利率趋势”。
2. 输入“加入苹果，比较净利率”。切换财年或指标，查看近五年的走势。悬停数据点可读数。
3. 点击“核对来源”查看每家公司的原始 10-K 文件。各公司财年不一定对应相同的日历区间。
4. 下载 CSV 和 Markdown 研报。点击“打印 / PDF”可通过浏览器保存含趋势图的 PDF。导出按当前选择重新计算，不包含聊天记录或模型生成的结论。

## 模型配置

默认本地规则模式不需要密钥，支持固定指标、公司、排名、近三年趋势和简报等关键词。对复杂问题可能识别不准，请核对页面选择。

点击页面右上角“本地模式”，选择 **DeepSeek**，填入本人 API Key 和支持工具调用的模型名，点击“应用设置”。默认模型为 `deepseek-flash`，可修改。选择服务后发送问题才会请求模型。

| 服务 | 密钥环境变量（可选） | 连接 |
| --- | --- | --- |
| DeepSeek | `DEEPSEEK_API_KEY` | api.deepseek.com |
| OpenAI | `OPENAI_API_KEY` | api.openai.com |
| Ollama | 无 | 127.0.0.1:11434，需提前启动并下载支持 tools 的模型 |

也可在启动前配置环境变量。页面填写的密钥保留在当前页面内存中，经本地服务转发，不写入项目文件。云模式会向所选服务发送问题、近期上下文及查询结果，每次成功回答通常需要两次请求，可能产生费用。不要在问题中提供机密资料。切换模型会清空对话。模型调用失败将显示错误，不会以规则结果冒充模型回复。

## 财务口径和复现

内置快照含 AAPL、MSFT、NVDA、AMD、TSLA、GOOGL、META、AMZN，覆盖 FY2019–2025，另含 AAPL、MSFT、NVDA 的 FY2026。共 59 个公司财年。数据取自 SEC EDGAR Company Facts，快照整理日期为 2026-12-23。按财年截止日期所在年份索引，默认展示覆盖最全的最近财年。

- 选取 10-K、FY、美元、时长 340 至 380 天的报表项。按同一申报编号和期间合并，保留报告当年的数据。未纳入后续修订表 10-K/A 或比较栏重述。
- 营收采用 US GAAP 营收标签，净利润取 NetIncomeLoss。毛利优先取 GrossProfit，缺失时以营收减销售成本计算。标签和申报编号保存在 `facts.json`。
- 同比为本期营收除以上期营收再减一。毛利率、净利率和研发费用率分别以毛利、净利润和研发费用除以营收。页面金额为亿美元，原数据为美元，CSV 百分比列为百分点数值。未提取的指标以破折号或空值展示。
- 点击“核对来源”中的“刷新 SEC”可更新单家公司。需按 [SEC 访问规范](https://www.sec.gov/os/accessing-edgar-data)提前将 `SEC_USER_AGENT` 设为包含真实联系邮箱的应用标识。刷新保存在本地 `.cache/`，不会改写版本库快照。
- 范围限于上述企业和结构化年度指标。没有实时行情、交易执行、财报全文检索或预测功能。模型文字可能有误，使用前请复核原始申报文件。

## 工具与数据流

```text
浏览器 → /api/ask → 关键词解析或模型选择工具
                    ↓ 校验公司、指标、财年及工具名
                rank / trend / report
                    ↓
          Python 计算 → 原始结果 + 可选模型解读 → 图表联动
```

每轮只允许一个白名单工具，不执行模型生成的 Python 或 SQL。模型先返回结构化参数，本地计算数字后再请求文字摘要。模型回复按纯文本渲染。页面不引用外部脚本或字体。

## 测试

```sh
python -m unittest -v
```

测试覆盖 10-K 提取、财务公式、缺失值、跨轮选择、工具参数校验、本地 HTTP 接口和模拟 DeepSeek 两轮 HTTP 交互。自动化测试不使用付费服务。真实模型验证可在页面中发送问题，确认返回“模型解读”。`/api/status` 仅返回当前进程已成功完成工具调用和摘要的模型服务名称。

研究演示用途，不构成投资建议。

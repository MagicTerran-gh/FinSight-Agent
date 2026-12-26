# FinSight · LangChain 与 LangGraph 财报研究台

基于 SEC 年报的财务研究工具，支持 8 家美股公司、7 项年度指标。默认使用本地数据和规则规划，可选接入支持工具调用的语言模型。

**示例问题**　比较英伟达和 AMD 2023 至 2025 财年的营收和毛利率趋势。

研究室会返回 12 条带 SEC 来源的财务记录和研究草稿。审批前可以关闭服务，重启后从历史记录继续核对。

```mermaid
flowchart LR
    P[研究规划] --> F[SQL 财务查询]
    P --> E[文档混合检索]
    F --> A[数据核查]
    E --> A
    A --> R{证据检查}
    R -->|补充规划一次| P
    R -->|通过| W[撰写草稿]
    W --> H[人工审批]
```

[工作流源码](workflow.py) · [规划与范围校验](planning.py) · [检索实现](knowledge_base.py) · [跨进程恢复测试](test_graph.py)

## 快速开始

Windows 用户先安装 Python 3.13，下载并解压仓库。首次启动需要联网安装依赖，离线研究无需 API Key。

双击 **start.cmd**，等浏览器打开 http://127.0.0.1:8776/ 。保持命令窗口运行，结束时按 Ctrl+C。start-studio.cmd 是同一个入口。

选择「本地模式」，在 **LangGraph 研究室** 输入「比较苹果和微软2023至2025年营收和毛利率」，点击「开始研究」。预期有 2 家公司、3 个财年、2 项指标，共 12 条财务记录。核对 SEC 链接后点「已核对，通过」，即可下载 Markdown。退回后可编辑问题重新生成。历史记录中可打开已通过报告并勾选沿用选择。

另一个入口「研究助手」适合单个指标的快捷问答。多指标、跨年研究、文档检索、审批和恢复请用研究室。旧 app.py 仅保留快捷接口兼容性，主服务入口是 studio.py。

启动脚本会创建独立的 .venv 并安装 requirements.lock 中的依赖。也可以从项目根目录手动启动。

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -X utf8 studio.py --open
~~~

## 运行路径

1. studio.py 接收输入。planning.py 在本地用规则规划，在线用 LangChain 的 with_structured_output(Plan) 生成计划。Python 检查公司、财年和支持的指标。
2. workflow.py 用 StateGraph 并行调用两个 LangChain 工具。financial_lookup 查询 SQL，document_search 检索文档。两路汇合后校验目标集合、金额、日期和来源。
3. 在线规划遇到部分数据缺失时允许一次带反馈的重新规划，禁止替换公司、年份和指标集合。若仍缺失就在报告列出。主要指标完全缺失或缺少所需解释文档时停止。
4. research.py 固定生成财务明细，模型只能补充定性草稿。程序检查引用范围、分句和新增数字。核对来源时还要人工检查结论是否真有证据支撑。
5. LangGraph 在 approval 节点调用 interrupt。重新打开服务后，同一报告可用 Command 恢复。通过或退回都会记入 approvals 表。退回后重新提交会建立新任务。
6. mcp_server.py 提供只读 stdio 工具。MCP 草稿不写入审批历史，默认只检索内置说明。

## 数据与隐私

- 自带 facts.json 是固定的 SEC 年报样本。覆盖 AAPL、MSFT、NVDA、AMD、TSLA、GOOGL、META、AMZN，指标为营收、净利润、营收同比、毛利率、净利率、研发费用和研发费用率。各公司财年不完全一致。刷新需设置 SEC_USER_AGENT 为应用名和真实联系邮箱。
- SQL 按快照版本、股票代码、财年、指标精确查询。财报取数和核查仍使用同一数据源，未实现独立数据源对账、历史时点回放或完整的修订财报处理。
- 本地模式无需 API Key。在线模式可在页面设置 OpenAI、DeepSeek 或 Ollama 和具体模型名。云端也可使用 OPENAI_API_KEY 或 DEEPSEEK_API_KEY 环境变量。模型需支持工具调用。Ollama 仅在选择它时才需要另行安装并准备模型。
- 放入 knowledge 目录的 PDF、Markdown 或 TXT 在勾选后才会参与研究。每个文件最多 15 MB，总计最多 1500 段。PDF 需要可提取文本。在线模式会把问题、财务记录、选中文档片段发送给所选提供商，可能产生费用。
- 默认用本地词频向量、BM25、RRF 和短语覆盖率重排。设置 FINSIGHT_EMBED_MODEL 可使用本机 Ollama 的向量模型。运行下列命令可预先建库。文档或模型变化会创建新索引，未变化时复用持久化 Qdrant 和文本清单，每个进程首次使用会重建 BM25。
- .cache 存放明文文档缓存、财务数据、报告和检查点。移走 knowledge 原文件不会清除已有缓存和历史报告。不要共享这个目录。凭据字段不进入图状态或后台任务，请勿将密钥写入问题或文档。不要给敏感资料开启外部追踪。
- 可设置 FINSIGHT_PASSWORD 开启本地 HTTP Basic 密码，用户名 research。默认仅绑定本机，单用户共享历史，没有多租户权限隔离。不要将其暴露到公网。

~~~powershell
.\.venv\Scripts\python.exe -X utf8 knowledge_base.py
~~~

## 可选后台任务

双击 start-worker.cmd 另开后台进程。页面默认走同步流式研究，API 客户端可使用持久化任务队列。后台任务不接受浏览器提供的密钥或父报告。云端模型需要在工作进程设置环境变量。

~~~powershell
$base = 'http://127.0.0.1:8776/api'
$body = @{question='比较苹果和微软近三年毛利率';symbols=@('AAPL','MSFT');year=2025;metric='margin'} | ConvertTo-Json
$job = Invoke-RestMethod "$base/jobs" -Method Post -ContentType 'application/json' -Body ([Text.Encoding]::UTF8.GetBytes($body))
Invoke-RestMethod "$base/jobs/$($job.id)"
~~~

状态为 done 时，在页面研究历史里打开报告进行审批。向 /api/jobs/{id}/cancel 发送空 JSON 对象可取消任务，下一步检查时停止保存结果，已在执行的外部调用可能继续。队列由 SQLite 管理。工作进程中断后租约约 5 分钟过期，最多尝试三次，重新执行可能产生额外模型费用。审批才是按图检查点恢复。

## 可选基础设施

默认 SQLite 加本地 Qdrant 足够运行。compose.yaml 只提供 PostgreSQL 和 Redis，不包含 Web 和工作进程。已安装 Docker 的开发者可在 PowerShell 中执行以下命令。请在同一环境配置下启动 Web 和 worker。

~~~powershell
$env:POSTGRES_PASSWORD = [guid]::NewGuid().ToString('N')
docker compose up -d
$env:FINSIGHT_POSTGRES = "postgresql://finsight:$($env:POSTGRES_PASSWORD)@127.0.0.1:55432/finsight"
$env:FINSIGHT_REDIS = 'redis://127.0.0.1:56379/0'
.\start.cmd
~~~

首次创建卷时妥善保存密码，后续连接沿用原值。PostgreSQL 存放财务索引和图检查点。报告、审批与队列仍使用本机 SQLite，Redis 用于唤醒 worker。切换存储前请先完成待审报告，系统不会自动迁移检查点。默认日志只记录任务 ID、节点和累计耗时等运行信息。可按组织策略配置 LangSmith，外部追踪可能包含研究内容。

## 验证和限制

双击 verify.cmd 运行依赖检查、单元测试、离线问答评测和 SQL 检索评测。测试使用本地模拟模型和临时报告库。离线实体检测依靠规则，可能漏识别或误判未覆盖公司，请核对报告标题和范围。没有实测云端模型质量、外部 PostgreSQL、Redis、Docker 或真实并发负载。当前版本用于本地研究和开发。

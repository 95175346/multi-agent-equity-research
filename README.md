# 多智能体投研协作平台 · Community

面向单股研究的多智能体工程演示。以并行取证、多空讨论、研究裁决、风险情景、风险评估和简报整合组织一次研究。对缺少的材料单独标注，研究报告和简报可从归档下载。

> 使用前请阅读 [NOTICE](NOTICE.md)。演示数据为合成样例，仅验证流程。

## 运行效果

[查看合成演示简报与验证范围](docs/report.md) · [查看报告归档截图](docs/images/reports.png)

![合成演示完成后的工作台，左侧为新任务表单，右侧为已归档任务](docs/images/work.png)

## 系统架构

```mermaid
flowchart LR
    UI[Vue 3 工作台] --> N[Nginx]
    N --> API[FastAPI]
    API -->|任务状态与查询| DB[(MongoDB)]
    API -->|入队| Q[(Redis)]
    Q -->|限时领取| W[ResearchWorker]
    W --> G[LangGraph]
    G --> T[数据工具]
    T --> AK[AKShare]
    T --> DB
    G --> L[模型服务]
    W -->|报告归档| DB
```

## 六阶段研究流程

```mermaid
flowchart TD
    A[按需并行取证] --> B[多空研究]
    B --> C[研究经理裁决]
    C --> D[风险交接与情景讨论]
    D --> E[风险经理评估]
    E --> F[研究整合员生成简报]
```

- Redis 通过租约与心跳支持超时重领。Worker 检查 MongoDB 最终状态，按任务去重归档。执行中断仍可能重复调用模型。
- 任务提交时固定提示词版本和配置摘要。Worker 校验配置，便于追踪同一输入在不同设置下的差别。
- Community 本地验证覆盖 Python 102 项、前端 10 项、类型检查和生产构建。另在私有环境中通过真实任务核对了 14 份报告、最终简报、版本与两种下载。单次运行不能证明模型的稳定性或收益。


## 快速体验

首次启动需要 Docker Compose。默认采用模拟模型和合成数据，无需供应商密钥。

```sh
docker compose up --build -d
docker compose ps
```

打开[研究工作台](http://127.0.0.1:3016/workspace)，使用默认样例 600519 与 2026-11-29，选择市场与基本面分析师及标准深度。提交后查看执行进度、六阶段报告、研究简报及 Markdown 下载。股票代码只用于演示路由，数值不代表真实公司。后端[就绪检查](http://127.0.0.1:8016/health/ready)。

## 配置与运行

- 默认仅绑定本机地址。仅在可信环境中使用。需要鉴权时复制 `.env.example` 为 `.env`，设置 `RESEARCH_API_KEY`。系统设置中的提示词编辑需要单独的 `PROMPT_ADMIN_KEY`。请勿提交本地配置。
- 在独立 MongoDB 库 `equity_community` 首次使用时初始化 19 份 Community 模板。管理页可编辑、发布和回退。新任务在入队前固定版本，历史任务保留原版本摘要。模型与数据源在系统设置页检查。
- 真实模式需要可用的数据和模型供应商密钥。配置 `RESEARCH_DEMO_MODE=false`，设置对应模型密钥后重新运行 Compose。使用 `docker compose run --rm worker python scripts/bootstrap_akshare.py --symbol 600519 --date YYYY-MM-DD` 准备数据，将日期替换为实际研究日。供应商调用可能产生费用。
- 结束演示使用 `docker compose down`，保留项目数据卷。

## 验证部署

启动后，在安装了 httpx 的本地 Python 环境中执行 `python scripts/check_demo.py`。脚本先确认服务处于演示模式，再通过前端代理提交一个任务，校验六阶段节点、提示词版本、归档详情和两种 Markdown 下载。若设置了鉴权，请在当前终端配置 `RESEARCH_API_KEY`。

## 工程测试

在 Python 3.11 虚拟环境中运行 `python -m pip install -e ".[dev]"` 和 `python -m pytest`。前端进入 `frontend` 运行 `npm ci`、`npm run test` 及 `npm run build`。本目录仅包含可独立运行的工程测试，不包含私有评测集。

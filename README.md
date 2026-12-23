# 智能旅行规划系统

基于大语言模型与检索增强的中文旅行规划助手（产品简称「智能旅游助手」）。用户描述目的地、天数、人数、预算与偏好后，系统按城市检索攻略、用高德核验地点，生成**带来源证据、可按天修改、可保存与导出**的多日行程。

课题名称：基于大语言模型的智能旅行规划系统。技术栈：Vue 3 + TypeScript / Python FastAPI / PostgreSQL + pgvector / 高德地图 / 阿里云百炼（Qwen 结构化输出 + 1024 维向量）。

## 核心功能

| 功能 | 体验 |
| --- | --- |
| 自然语言规划 | 自动提取目的地、天数、人数和全员预算，检查缺失信息 |
| 三档体验 | 单方案或省钱、轻松、舒适方案对比与采用 |
| 时间轴与地图 | 按日展示核验地点、路线示意、预算及价格依据 |
| 局部修改 | 锁定活动，按日生成候选版本，确认或放弃 |
| 账号与交付 | 历史筛选、版本查看、可撤销分享、Markdown/PDF/ICS 导出 |

## 界面展示

已有脱敏截图展示真实页面及历史真实回包重放。截图预算属于各自原始样例，最新实测见最终验收报告。

![旅行规划首页（历史回放）](docs/assets/public-demo/home.png)

![三方案对比（历史真实回包重放）](docs/assets/public-demo/comparison.png)

[移动端对比](docs/assets/public-demo/comparison-mobile.png) · [真实地图与时间轴](docs/assets/public-demo/schedule-map.png) · [真实锁定活动及候选差异](docs/assets/public-demo/revision-diff.png)

## 系统架构

```mermaid
flowchart LR
    Web[Vue 浏览器] --> API[FastAPI]
    API --> DB[(PostgreSQL + pgvector)]
    Worker[独立 Worker] --> DB
    Worker --> Model[百炼 Qwen]
    Worker --> Map[高德地图 Web 服务]
    Web --> JS[高德地图 JS SDK]
```

## 国内目的地与混合检索

支持按需查询中国境内城市和县级目的地，包括港澳台城市级查询。城市目录与攻略库分离，城市名及中心坐标通过高德核验后登记。自然语言解析、目的地搜索均使用动态目录。已有攻略与价格库优先，联网资料、地图候选和本地向量检索并行，多方案共享检索上下文。联网来源快照保留获取时间与有效期；港澳台公开价格保留原币，只有具备来源和日期的有效汇率才进行人民币折算。

已有数据库须执行 `012_web_evidence_and_city_pois.sql` 及 `013_city_centers.sql`。联网检索使用原有百炼模型及 API Key，无新增第三方账号依赖。地图和网页查询存在供应商额度及数据覆盖约束。真实测试、调用量及剩余限制见 [国内城市全覆盖与联网检索升级验收报告](docs/国内城市全覆盖与联网检索升级验收报告.md)。

## 当前状态

| 部分 | 产物 | 状态 |
| --- | --- | --- |
| 需求与设计 | `docs/交接说明.md`、`docs/openapi.yaml` | 功能范围、技术设计与接口契约 |
| 接口契约 | `docs/openapi.yaml` | 30 个 HTTP 操作（26 条路径）；与 FastAPI 生成的 OpenAPI 计数一致 |
| 模型接入 | `app/adapters/dashscope.py`、`app/schemas.py`、`app/services/ai.py`、`compact_plan.py` | 百炼结构化生成、紧凑行程格式、引用与业务校验；后端测试覆盖 API、服务及 PostgreSQL 数据访问 |
| 数据库 | `database/migrations/001—013` | PostgreSQL 17.12 + pgvector 0.8.0。008 新增编辑范围，009 支持 ICS 日历导出，010 新增分享链接，011 新增任务结果元数据，012 支持联网证据及行政区地点归属，013 新增中心坐标。 |
| 评测数据 | `evaluation/*.jsonl` | 30 条规划样例 + 37 条检索查询；检索标注已定稿（`label_status=final`） |
| Web API | `backend/app/main.py`、`app/api/`（含 `share_links.py`） | 已注册 30 个 HTTP 操作：健康检查、账号与会话、城市与天气、需求解析、行程与版本读写、生成/修改/导出任务、导出下载、路线距离、创建/查询/撤销分享及只读访问 |
| 前端页面 | `frontend/` | P00—P06 与评测页已交付；`npm run lint` / `npm run build` 通过 |
| 检索 / 地图 | `app/services/retrieval.py`、`app/adapters/amap.py` | 已实现：查询改写 + 同城召回；高德候选与同城校验 |
| Worker | `app/worker.py`、`app/job_store.py`、`app/services/generation.py` | 独立 Worker 轮询领取任务、租约与心跳、阶段推进、失败重试及启动清扫；多方案结果通过 `jobs.result_meta` 保存引用 |
| 方案与预算 | `app/services/alternatives.py`、`price_catalog.py`、`app/budget_text.py`、`app/plan_writer.py` | 支持单方案及多方案对比、结构化消费价格参考与来源快照；按明细汇总整数分、预算提示与缺项核对 |
| 导出 | `app/services/exporting.py`、`app/api/exports.py` | Markdown、PDF（PyMuPDF 内置中文字体）、ICS（需出发日期）渲染、落盘与下载 |
| 分享 | `app/share_store.py`、`app/api/share_links.py` | 已确认版本可创建、查询、撤销只读分享链接，支持有效期与只读访问校验 |
| 路线 / 图片 | `app/services/routes.py`、`app/services/place_photos.py` | F12 驾车/步行距离与耗时、地点图片（高德 `place/detail`，落库 `pois.photos`）均已实现；高德已核验图片域名的 URL 在读取时统一为 HTTPS |

行程生成、编辑和导出由独立 Worker 处理。P0 闭环（F00—F09）与 P1 的 F11、F12、F13 均已完成；剩余事项见下文「已知风险」。

真实连通性（2026-12-15 冒烟，`status: passed`）：LLM `qwen3.7-plus-2026-05-26` 通过；嵌入 `qwen3.7-text-embedding-flash` 通过，返回 **1024 维**（该模型默认即 1024，传 `dimensions=1024` 结果一致）。原定快照 `...-2026-08-16` 在该账号下不存在，已按官方 ID 更正。端到端另由 `scripts/check_embedding_db.py` 验证：真实向量可写入 `chunks.embedding vector(1024)` 并按 `<->` 排序。

## 文档索引

按权威性排序，冲突时以上位文件为准。

| 文件 | 用途 |
| --- | --- |
| [docs/openapi.yaml](docs/openapi.yaml) | 前后端唯一接口契约，先改它再改代码 |
| [docs/测试计划.md](docs/测试计划.md) | 用例 TC-F00—TC-F13、评测协议、验收清单 |
| [docs/模型接入与M2验证.md](docs/模型接入与M2验证.md) | 百炼接入的冻结配置、行为约束与冒烟方法 |
| [docs/交接说明.md](docs/交接说明.md) | 交给编码代理或新协作者时的环境、约束、任务顺序与已知坑 |
| [docs/前端现状与交接.md](docs/前端现状与交接.md) | 前端已完成能力、依赖事故记录与遗留项 |
| [docs/F10评估报告.md](docs/F10评估报告.md) | 检索对比实验、规划样例评测、可观测性与复现命令 |
| [database/README.md](database/README.md) | 迁移顺序、执行方式、由应用层保证的约束 |
| [evaluation/README.md](evaluation/README.md) | 评测数据格式与标注状态 |


## 目录结构

```
backend/
  app/
    __init__.py
    config.py               模型、端点与冻结配置
    db.py                   PostgreSQL 连接与依赖检查
    main.py / main_helpers.py
                            FastAPI 入口、响应辅助
    schemas.py / errors.py   请求与输出 Schema、错误码
    security.py / rate_limit.py
                            密码、会话与 CSRF 安全机制、限流
    observability.py         结构化日志与指标
    auth_store.py / itinerary_store.py / revision_store.py
    job_store.py / poi_store.py / share_store.py
                            账号、行程、版本、任务、地点、分享数据访问
    plan_writer.py           事务写入活动、预算及证据
    budget_text.py           预算建议、费用缺项及提示整理
    maintenance.py           过期任务与数据维护
    worker.py                独立 Worker 轮询与阶段推进
    adapters/
      __init__.py
      amap.py / dashscope.py / maps.py
                            高德、百炼适配器与地图契约
    api/
      __init__.py
      auth.py / catalog.py / planning.py / itineraries.py
      jobs.py / exports.py / routes.py / share_links.py
                            API 路由，健康检查由 main.py 注册
    services/
      __init__.py
      ai.py / compact_plan.py / planning.py
                            模型服务、紧凑生成、需求解析
      generation.py / alternatives.py / editing.py
                            生成、多方案、局部编辑及锁定活动
      retrieval.py / candidates.py / chunks.py
                            攻略召回、同城候选及分块
      price_catalog.py       结构化消费价格与来源快照
      weather.py / routes.py / place_photos.py / exporting.py
                            天气、路线、图片及导出
  data/                      城市攻略、来源记录及结构化价格目录 prices/
  scripts/                   真实链路检查、冒烟 / 评测 / 指标汇总
  tests/                     后端单测及本机数据库集成测试
database/migrations/         001 知识库 / 002 账号 / 003 地点 / 004 行程
                             005 攻略城市 / 006 对照城市 / 007 地点图片
                             008 编辑范围 / 009 ICS 导出 / 010 分享链接
                             011 任务结果元数据
frontend/src/                P00—P06 页面、评测页、请求层与 OpenAPI 类型
docs/                        openapi.yaml、测试计划、模型接入说明、交接与评估报告
evaluation/                  固定评测集
artifacts/m2/status.json     最近一次冒烟结果
```

## 快速开始

环境需要 Python 3.12、Node.js 24、PostgreSQL 17 和已安装的 pgvector 扩展。以下是 Windows PowerShell 示例。

### 1. 安装依赖

```powershell
git clone https://github.com/lzq-prag/smart-travel-planner.git
cd smart-travel-planner
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend/requirements.lock.txt
.venv\Scripts\python.exe -m pip install --no-deps -e "backend[test,dev]"
npm.cmd --prefix frontend ci
```

### 2. 初始化数据库

先安装与 PostgreSQL 版本匹配的 pgvector，再创建开发数据库和专用账号。下面假设 PostgreSQL 客户端已加入 PATH。

```powershell
createuser -U postgres -P travel_app
createdb -U postgres -O travel_app travel
psql -U postgres -d travel -v ON_ERROR_STOP=1 -c "CREATE EXTENSION IF NOT EXISTS vector;"
Get-ChildItem database/migrations/*.sql | Sort-Object Name | ForEach-Object {
    psql -U travel_app -d travel -v ON_ERROR_STOP=1 -f $_.FullName
    if ($LASTEXITCODE -ne 0) { throw "数据库迁移失败：$($_.Name)" }
}
```

迁移只执行一次。升级已有库时执行尚未应用的文件，详情见 [database/README.md](database/README.md)。

### 3. 配置与攻略导入

```powershell
Copy-Item .env.example .env
Copy-Item frontend/.env.example frontend/.env.local
```

在根目录 `.env` 中填写自己的 `DATABASE_URL`、`SESSION_SECRET`、`DASHSCOPE_API_KEY`、`AMAP_API_KEY`。使用安全随机会话密钥（可运行 `python -c "import secrets; print(secrets.token_hex(32))"` 生成），数据库密码中的特殊字符按 URL 编码。前端 `.env.local` 可选配置自己的 `VITE_AMAP_JS_KEY` 和 `VITE_AMAP_JS_SECURITY`，用于在线地图。

```powershell
.venv\Scripts\python.exe -m backend.scripts.ingest_guides
.venv\Scripts\python.exe -m backend.scripts.smoke_ai --output artifacts/m2/status.json
```

攻略导入和冒烟使用真实百炼接口，需要模型访问权限与额度。未导入攻略时使用地图候选降级分支。

### 4. 启动三个进程

在项目根目录分别打开三个终端执行。

```powershell
# 终端 1：API
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
# 终端 2：Worker
.venv\Scripts\python.exe -m backend.scripts.run_worker
# 终端 3：前端
npm.cmd --prefix frontend run dev
```

访问 http://127.0.0.1:5173 注册并登录。API 健康检查路径为 `/api/v1/health`，接口契约见 [OpenAPI](docs/openapi.yaml)。只启动 API 时异步任务会停留在排队状态。

### 5. 回归验证

```powershell
.venv\Scripts\python.exe -m pytest -q backend/tests
npm.cmd --prefix frontend run lint
npm.cmd --prefix frontend run build
```

部分数据库集成测试需要可用的已迁移开发库和历史地点目录。真实规划评测说明见 [F10 评估报告](docs/F10评估报告.md)。

## 已冻结的决策

影响代码和运行的主要约定如下。

- **账号**：用户名密码登录与修改密码，历史长期保存在账号下，换设备可见；不做找回密码、验证、第三方登录、角色分级。
- **模型**：`qwen3.7-plus-2026-05-26`（快照）、`qwen3.7-text-embedding-flash`（官方 ID，无日期后缀；默认输出 1024 维）、1024 维、单次 60 秒、总 90 秒；配置层强制，无 fallback，换模型必须先改文档。
- **城市码**：6 位数字，采用市级行政区划码，对应高德市级 `adcode`，区别于 `citycode`；其他来源经 `provider_city_code` 映射。
- **金额**：整数分存储与计算，界面显示元；不信任模型给出的总额。
- **范围**：单城市、1—5 天、1—6 人、不含往返大交通；P1（天气、路线、图片、PDF）按工期实施。

## 已知风险

1. **规划样例验收**：2026-12-17 全量真实生成首轮通过 14/25，串行复跑失败项后累计通过 16/25。2026-12-23 定向真实复测其余九条全部成功（均值 33.062 秒、最近秩 P95 45.213 秒），跨轮累计 25/25。单日编辑采用目标日输出后，20 次串行复测 P95 为 29.3 秒，达到 30 秒目标。
2. **密钥管理**：通过本地 `.env` 设置百炼、高德和会话密钥，生产环境使用独立密钥；更换配置后可重跑 `scripts.smoke_ai`。
4. **语料覆盖**：7 个城市有攻略（福州、厦门、北京、成都、大理、三亚、西安），未收录城市按需登记并走联网检索及高德候选分支；新增本地攻略时更新 `documents.license_note`。
5. **图片外链**：高德 `store.is.autonavi.com` 的真实图片已通过 HTTPS 核查，`itinerary_store.py` 在地点照片响应处改写该域名的 HTTP URL。目标 HTTPS 部署仍需实际浏览器验证，其他图片域名需单独核查。上线时按自己的 HTTPS 环境验证图片和地图。
6. **测试基线**：2026-12-21 实际执行 `.venv\Scripts\python.exe -m pytest -q backend/tests`，344 项通过、零跳过，58.94 秒；有一条 Starlette TestClient 依赖弃用警告。2026-12-23 全量回归 349 项通过、前端 lint 和 build 通过。

## 变更纪律

- 需求或接口变更：先改设计文档与 `docs/openapi.yaml`，再改代码与测试；错误码新增必须在附录 A 登记。
- 评测集冻结后只增不改；新增样例另立版本文件并说明原因。
- `.env`、密钥、日志与导出的用户数据不提交；错误响应不得包含密钥、提示词或供应商原始文本。

## 最终验收

[最终质量优化与交付验收报告](docs/最终质量优化与交付验收报告.md)。

## 数据合规

攻略内容仅用于本项目研究，入库时记录来源链接、获取时间与许可说明；地图与模型调用遵守供应商条款；MVP 不采集身份证件、支付信息与精确住址。

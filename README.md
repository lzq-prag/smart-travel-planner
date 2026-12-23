# 智能旅行规划系统

基于大语言模型与检索增强的中文旅行规划助手（产品简称「智能旅游助手」）。用户描述目的地、天数、人数、预算与偏好后，系统按城市检索攻略、用高德核验地点，生成**带来源证据、可按天修改、可保存与导出**的多日行程。

课题名称：基于大语言模型的智能旅行规划系统。技术栈：Vue 3 + TypeScript / Python FastAPI / PostgreSQL + pgvector / 高德地图 / 阿里云百炼（Qwen 结构化输出 + 1024 维向量）。

## 当前状态

| 部分 | 产物 | 状态 |
| --- | --- | --- |
| 需求与设计 | `docs/交接说明.md`、`docs/openapi.yaml` | 功能范围、技术设计与接口契约 |
| 接口契约 | `docs/openapi.yaml` | 29 个 HTTP 操作（25 条路径）；与 FastAPI 生成的 OpenAPI 计数一致 |
| 模型接入 | `app/adapters/dashscope.py`、`app/schemas.py`、`app/services/ai.py`、`compact_plan.py` | 百炼结构化生成、紧凑行程格式、引用与业务校验；后端测试覆盖 API、服务及 PostgreSQL 数据访问 |
| 数据库 | `database/migrations/001—011` | PostgreSQL 17.12 + pgvector 0.8.0。008 新增编辑范围，009 支持 ICS 日历导出，010 新增分享链接，011 新增任务结果元数据。 |
| 评测数据 | `evaluation/*.jsonl` | 30 条规划样例 + 37 条检索查询；检索标注已定稿（`label_status=final`） |
| Web API | `backend/app/main.py`、`app/api/`（含 `share_links.py`） | 已注册 29 个 HTTP 操作：健康检查、账号与会话、城市与天气、需求解析、行程与版本读写、生成/修改/导出任务、导出下载、路线距离、创建/查询/撤销分享及只读访问 |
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

```powershell
# 1. 后端依赖（Python 3.12，独立虚拟环境，不继承系统包）
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend/requirements.lock.txt
.venv\Scripts\python.exe -m pip install --no-deps -e "backend[test,dev]"

# 2. 配置：复制 .env.example 为 .env，填入 DASHSCOPE_API_KEY 与 AMAP_API_KEY（两者均已具备）
if (-not (Test-Path .env)) { Copy-Item .env.example .env }

# 3. 离线测试（不访问网络）
.venv\Scripts\python.exe -m pytest -q backend/tests

# 4. 真实连通性冒烟（需要密钥）
Push-Location backend
..\.venv\Scripts\python.exe -m scripts.smoke_ai --output ../artifacts/m2/status.json
Pop-Location

# 5. 数据库（本机已初始化并执行过迁移，日常只需启动服务）
powershell -NoProfile -ExecutionPolicy Bypass -File database\db.ps1 start
powershell -NoProfile -ExecutionPolicy Bypass -File database\db.ps1 status
# 连接串在 .env 的 DATABASE_URL。新建或既有库升级按 database/README.md 的最新迁移说明执行，不重复执行已应用的迁移。

# 6. 前端（Node.js 24 + npm；首次安装或从 Git 恢复时执行 npm ci）
Push-Location frontend
npm.cmd ci
npm.cmd run lint        # ESLint 9 flat config，检查 src 下页面与请求层
npm.cmd run build       # vue-tsc 类型检查 + vite 构建
npm.cmd run dev
# 浏览器访问 http://127.0.0.1:5173；Ctrl+C 停止后执行 Pop-Location
```

后端依赖版本记录在 `backend/requirements.lock.txt`（Python 3.12 / Windows 环境快照），前端版本由 `frontend/package-lock.json` 锁定。更新依赖后应重新验证并更新锁文件。前端类型检查、代码检查、构建和接口类型生成命令见 `frontend/README.md`。业务联调需要同时启动数据库、后端（`uvicorn app.main:app --port 8000`，在 `backend/` 下执行）与 Worker（`python -m scripts.run_worker`）；只起后端时任务会一直停在 `queued`。

## 已冻结的决策

完整清单见设计文档附录 B，以下为影响编码的几条：

- **账号**：用户名密码登录与修改密码，历史长期保存在账号下，换设备可见；不做找回密码、验证、第三方登录、角色分级。
- **模型**：`qwen3.7-plus-2026-05-26`（快照）、`qwen3.7-text-embedding-flash`（官方 ID，无日期后缀；默认输出 1024 维）、1024 维、单次 60 秒、总 90 秒；配置层强制，无 fallback，换模型必须先改文档。
- **城市码**：6 位数字，采用市级行政区划码，对应高德市级 `adcode`，区别于 `citycode`；其他来源经 `provider_city_code` 映射。
- **金额**：整数分存储与计算，界面显示元；不信任模型给出的总额。
- **范围**：单城市、1—5 天、1—6 人、不含往返大交通；P1（天气、路线、图片、PDF）按工期实施。

## 已知风险

1. **规划样例验收**：2026-12-17 全量真实生成首轮通过 14/25，串行复跑失败项后累计通过 16/25。其余 9 条模型超时。单日编辑采用目标日输出后，20 次串行复测 P95 为 29.3 秒，达到 30 秒目标。
2. **密钥管理**：通过本地 `.env` 设置百炼、高德和会话密钥，生产环境使用独立密钥；更换配置后可重跑 `scripts.smoke_ai`。
4. **语料覆盖**：7 个城市有攻略（福州、厦门、北京、成都、大理、三亚、西安），其余 10 个城市走高德候选分支，属设计内降级；扩大证据链覆盖需补语料并更新 `documents.license_note`。
5. **图片外链**：高德 `store.is.autonavi.com` 的真实图片已通过 HTTPS 核查，`itinerary_store.py` 在地点照片响应处改写该域名的 HTTP URL。目标 HTTPS 部署仍需实际浏览器验证，其他图片域名需单独核查。详情见 `docs/密钥轮换与上线检查清单.md`。
6. **测试基线**：2026-12-21 实际执行 `.venv\Scripts\python.exe -m pytest -q backend/tests`，344 项通过、零跳过，58.94 秒；有一条 Starlette TestClient 依赖弃用警告。前端 lint 与生产构建此前通过，本次仅复测后端。

## 变更纪律

- 需求或接口变更：先改设计文档与 `docs/openapi.yaml`，再改代码与测试；错误码新增必须在附录 A 登记。
- 评测集冻结后只增不改；新增样例另立版本文件并说明原因。
- `.env`、密钥、日志与导出的用户数据不提交；错误响应不得包含密钥、提示词或供应商原始文本。

## 数据合规

攻略内容仅用于本项目研究，入库时记录来源链接、获取时间与许可说明；地图与模型调用遵守供应商条款；MVP 不采集身份证件、支付信息与精确住址。

# 数据库：迁移与本机环境

PostgreSQL 17.12 + pgvector 0.8.0。迁移文件**按编号顺序各执行一次**。已迁移至 010 的库只需执行 011。

常驻 Worker 每 10 秒续租和检查过期任务，30 秒无心跳的任务标记为中断。使用 `python -m scripts.run_worker --retention` 可额外启用每小时物理清理，范围为 24 小时以上的未保存草稿、无依赖候选和已过期导出文件，以及过期 7 天以上的会话和旧日志。已有确认版和仍被引用的版本会保留。

**本机状态（2026-12-18）**：`travel` 库已执行至 011，确认 14 张表（含 `share_links`）、17 个城市、`chunks.embedding` 为 `vector(1024)`，近邻查询（`<->`）已验证可用。**不要重复执行迁移**，否则会因对象已存在而失败。

## 本机环境

| 项 | 值 |
| --- | --- |
| 程序目录 | `D:\pg17\pgsql`（官方 zip 版，17.12，未注册 Windows 服务） |
| 数据目录 | `D:\pg17\data`（`initdb` 初始化，UTF-8，`--locale=C`） |
| 日志 | `D:\pg17\logs\server.log` |
| 端口 / 库 | `127.0.0.1:5432` / `travel` |
| 超级用户 | `postgres`（密码见 `D:\pg17\db-password.txt`，同时写入项目 `.env` 的 `DATABASE_URL`；本机开发库为弱口令，服务只监听 127.0.0.1） |
| 扩展 | pgvector 0.8.0，从源码用 VS2022（MSVC 14.44 / SDK 10.0.26100）编译安装 |

启动与停止（任选其一）：

```powershell
# 推荐：脚本封装了“分离启动”，不会卡住当前终端
powershell -NoProfile -ExecutionPolicy Bypass -File database\db.ps1 start
powershell -NoProfile -ExecutionPolicy Bypass -File database\db.ps1 status
powershell -NoProfile -ExecutionPolicy Bypass -File database\db.ps1 stop
```

```powershell
# 直接调用（注意：在 PowerShell 里前台调用 pg_ctl start 会因句柄继承而挂住）
D:\pg17\pgsql\bin\pg_ctl.exe -D D:\pg17\data -l D:\pg17\logs\server.log -w start
```

> 未注册 Windows 服务 = 开机不会自启，每次开发前执行一次 `db.ps1 start`。若要注册服务（需管理员）：
> `D:\pg17\pgsql\bin\pg_ctl.exe register -N postgresql-17 -D D:\pg17\data`

## 执行顺序

| 文件 | 内容 | 依赖 | 关键对象 |
| --- | --- | --- | --- |
| `001_knowledge_base.sql` | 知识库 | 需要预先安装 pgvector | `cities`、`documents`、`chunks`、`vector(1024)` |
| `002_users.sql` | 账号与会话（F00） | 无 | `users`、`user_sessions` |
| `003_catalog.sql` | 地点目录与城市种子 | 001 | `pois` + 11 个城市种子（005/006 再补 6 个） |
| `004_itinerary.sql` | 行程、版本、预算、证据、任务、导出 | 001、002、003 | `itineraries`、`revisions`、`activities`、`budget_items`、`evidence`、`jobs`、`exports` |
| `005_cities_guides.sql` | 攻略城市种子 | 001、003 | 北京、成都、大理、三亚、西安 5 个城市 |
| `006_cities_extra.sql` | 无攻略对照城市 | 001、003 | 上饶市（361100），用于评测对照 |
| `007_poi_photos.sql` | 地点图片 | 003 | `pois.photos jsonb`，保存高德 `place/detail` 的图片（默认空数组） |
| `008_revision_edit_scope.sql` | 编辑范围 | 004 | `revisions.edit_day_index`，保存新编辑版本的目标日 |
| `009_export_ics.sql` | 日历导出 | 004 | 放宽 `exports_format_check`，允许 `ics` |
| `010_share_links.sql` | 只读分享 | 002、004 | `share_links` 与分享记录索引 |
| `011_jobs_result_meta.sql` | 多方案对比 | 004 | `jobs.result_meta` 保存备选方案引用 |

**新建环境**（换机器、重建库）时按序执行：

```powershell
$env:PGPASSWORD = (Get-Content D:\pg17\db-password.txt | Select-Object -First 1) -replace '^postgres 密码: ',''
$env:PGCLIENTENCODING = 'UTF8'
$psql = 'D:\pg17\pgsql\bin\psql.exe'
& $psql -h 127.0.0.1 -U postgres -d postgres -c "CREATE DATABASE travel ENCODING 'UTF8' TEMPLATE template0;"
foreach ($f in '001_knowledge_base.sql','002_users.sql','003_catalog.sql','004_itinerary.sql','005_cities_guides.sql','006_cities_extra.sql','007_poi_photos.sql','008_revision_edit_scope.sql','009_export_ics.sql','010_share_links.sql','011_jobs_result_meta.sql') {
    & $psql -h 127.0.0.1 -U postgres -d travel -v ON_ERROR_STOP=1 -f "database\migrations\$f"
}
```

`-v ON_ERROR_STOP=1` 是必须的：每个文件以 `BEGIN;` 开始，出错即整体回滚。执行后确认：

```sql
SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';   -- vector | 0.8.0
SELECT format_type(atttypid, atttypmod) FROM pg_attribute
 WHERE attrelid = 'chunks'::regclass AND attname = 'embedding';          -- vector(1024)
SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public';  -- 14
SELECT count(*) FROM cities;                                             -- 17
```

## 设计决定

- **主键与时间**：业务主键统一 UUID；时间戳为 `timestamptz`，按 UTC 写入、按 Asia/Shanghai 展示；出行日期为 `date`；金额为 `bigint` 整数分。
- **枚举**：文档写 `enum`，SQL 用 `text + CHECK` 实现。语义一致，且新增取值只需改约束，不必处理 `ALTER TYPE` 的连锁依赖。
- **城市码**：`varchar(6)`，CHECK 为 6 位数字，取市级 `adcode`（区别于高德 `citycode`）；其他来源经 `provider_city_code` 映射。
- **`has_local_guides`**：不落列，由 `documents` 是否存在 `status = 'active'` 的记录派生，避免与检索状态不一致。
- **不可变版本**：`revisions`、`activities`、`budget_items`、`evidence` 建好后只插入不更新；只有 `itineraries` 有 `updated_at` 触发器。
- **当前版本**：`itineraries.current_revision_id` 用 `DEFERRABLE INITIALLY DEFERRED` 外键，允许“先插入 revision 再切换当前版本”在同一事务内完成；“该版本必须属于同一行程且已确认”由应用层在事务内校验。
- **幂等**：`jobs` 上 `(owner_user_id, type, idempotency_key)` 唯一；`jobs_one_active_per_owner` 部分唯一索引保证单账号同时只有一个 generate/edit 任务。
- **任务领取**：`jobs_claim` 部分索引覆盖 `queued`/`running`，Worker 用 `FOR UPDATE SKIP LOCKED` 领取。

## 由应用层保证的约束

SQL 只能保证行内与唯一性，以下规则在服务端事务内校验，测试须覆盖：

1. `current_revision_id` 属于同一行程且 `status = 'confirmed'`。
2. `parent_revision_id` 属于同一行程且版本号更小。
3. 同一版本同一天的 `start_time`/`end_time` 不交叠（`time` 可为空，无法用排除约束覆盖）。
4. `evidence_ids`（`activities` 的 jsonb 列）与 `evidence` 表的行保持一致：前者是模型契约的引用快照，后者是可查询的事实，写入时同一事务双写。
5. 逻辑删除后拒绝新任务提交、查询与下载；物理清理先撤销访问再删文件。

## pgvector 的安装记录

官方 release **不提供 Windows 预编译包**（v0.8.0 的 assets 只有源码 zip），必须自行编译。本机步骤：

```powershell
# 1) 取源码并解压到不含中文的路径
Invoke-WebRequest 'https://codeload.github.com/pgvector/pgvector/zip/refs/tags/v0.8.0' -OutFile pgvector-0.8.0.zip
Expand-Archive pgvector-0.8.0.zip -DestinationPath C:\Users\Public\pgvb

# 2) 手工导入 MSVC 环境（本机直接 call vcvars64.bat 会报错，故手动设 INCLUDE/LIB）
$msvc='C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Tools\MSVC\14.44.35207'
$sdk='C:\Program Files (x86)\Windows Kits\10'; $v='10.0.26100.0'
$env:Path="$msvc\bin\Hostx64\x64;$env:Path"
$env:INCLUDE="$msvc\include;$sdk\Include\$v\ucrt;$sdk\Include\$v\shared;$sdk\Include\$v\um"
$env:LIB="$msvc\lib\x64;$sdk\Lib\$v\ucrt\x64;$sdk\Lib\$v\um\x64"
$env:PGROOT='D:\pg17\pgsql'

# 3) 编译并安装到 PostgreSQL 目录
cd C:\Users\Public\pgvb\pgvector-0.8.0
nmake /F Makefile.win
nmake /F Makefile.win install
```

安装后用 `CREATE EXTENSION vector;` 启用（001 迁移已包含）。

## 回滚

迁移只前滚。009 在同一事务内替换导出格式约束，不删除表或数据。开发期重建库：删除并重建数据库后按序重跑迁移文件，或在测试库上验证。不要在生产库上手工删列或约束。

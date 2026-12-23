# 评测数据

固定评测集，供 F10 与 `docs/测试计划.md` 第 4 节使用。格式为 JSONL，每行一个对象，UTF-8，不含真实用户数据与密钥。

## 文件

| 文件 | 条数 | 用途 |
| --- | --- | --- |
| `planning_cases.jsonl` | 30 | 规划样例：15 本地（福州）、10 无攻略城市、5 缺失或冲突 |
| `retrieval_queries.jsonl` | 37 | 检索查询与相关主题标注，含错城与无相关片段样例；标注状态 `final`，主题已按真实语料校验 |

## `planning_cases.jsonl`

两类记录，以 `kind` 区分：

```json
{"case_id":"FZ-01","kind":"plan","group":"local","city":"福州",
 "request":{"city_code":"350100","start_date":"2026-12-12","days":3,"people":2,
            "budget_fen":300000,"currency":"CNY","excluded_costs":["intercity_transport"],
            "preferences":["历史街区","当地美食"],"pace":"relaxed","notes":"不含往返车票"},
 "expect":{"generatable":true,"must_cover_all_days":true},
 "case_note":"第二天下午少走路的修改基线"}
```

- `kind=plan`：`request` 必须能通过 `backend/app/schemas.py` 的 `TripRequest` 严格校验（`extra="forbid"`），共 25 条。
- `kind=parse`：`text` 送入 `POST /requirements/parse`；`expect.fields` 给出四个核心字段的期望取值或 `null`，`missing_fields` 必须与其中实际为 `null` 的字段完全一致，`conflicts` 只列有冲突的核心字段，共 5 条。

`group` 取值：`local`（15）、`no_guide`（10）、`missing`、`conflict`（合计 5）。

## `retrieval_queries.jsonl`

```json
{"query_id":"RQ-02","city_code":"350100","query":"福州鱼丸和锅边糊哪里能吃到",
 "relevant_topics":["福州鱼丸","锅边糊","当地小吃"],"has_relevant":true,
 "label_status":"final","note":"餐饮类召回"}
```

- `relevant_topics`：该查询在理想语料中应被召回的主题或 POI 名称。
- `has_relevant=false`：该查询没有相关片段（如 `RQ-21` 是错城查询），统计 Recall@5 时单独列出，不计入均值。
- `label_status=final`：语料已入库（7 份启用攻略、94 段可检索向量），主题已按真实 chunk 校验并定稿；Recall@5 结果见 `artifacts/f10/retrieval_eval.json` 与 `docs/F10评估报告.md`。语料变更后需重新标注并保留旧版本。
- 规划样例涉及的 17 个城市已在 `database/migrations/003_catalog.sql`、`005_cities_guides.sql`、`006_cities_extra.sql` 中置为 `enabled`，可直接执行；新增城市须同时补种子与样例，否则样例会因城市未启用而失败。

## 校验

```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest tests/test_evaluation_data.py -q
```

校验覆盖：条数与分组名额、`case_id` 唯一、`request` 通过 `TripRequest`、`missing_fields` 与字段一致、`has_relevant` 与标注一致、城市覆盖与错城样例存在。

## 使用约定

- 评测集冻结后只增不改；确需修改时新建 `planning_cases.v2.jsonl` 并在测试计划中记录变更原因，避免用改样例的方式让指标变好看。
- 三方案对比（无检索 / 同城基础检索 / 优化检索）必须使用同一批样例与同一模型参数。
- 每次运行记录：数据文件版本、模型名、索引版本、运行时间、失败样例。

## 标注校验

F10 评测脚本会先校验标注与语料是否一致：每条正例的 `relevant_topics` 必须能在该城市的
`active` 文档中找到。2026-12-03 的校验发现初版 30 条里有 5 条标注了语料不存在的主题
（朱紫坊、锅边糊、福州动物园、福州市博物馆、福州两日游），已按真实语料改写；
语料无依据的查询（气候、温泉、地铁）转为负例，用于检验“无证据不编造”。

当前统计：37 条中 25 条正例、12 条负例；城市分布为福州 22、厦门 8、泉州 4、漳州/南昌/南平各 1。
结果见 `docs/F10评估报告.md`。

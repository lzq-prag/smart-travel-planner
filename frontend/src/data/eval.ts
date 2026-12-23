// 由 .work/status-report/gen_eval_ts.py 从 artifacts/f10/*.json 生成，请勿手改。
// 生成时间：2026-12-17 21:20

export const evalMeta = {
  queries: 37,
  labelIssues: 0,
} as const

export const retrievalEval = {
  queries: 37,
  modes: [
  {
    "id": "vector",
    "label": "向量召回",
    "evaluated": 25,
    "recall1": 0.72,
    "recall3": 0.8533,
    "recall5": 0.9467,
    "hit1": 0.84,
    "hit3": 0.92,
    "hit5": 0.96,
    "cityViolations": 0
  },
  {
    "id": "rewrite",
    "label": "查询改写",
    "evaluated": 25,
    "recall1": 0.76,
    "recall3": 0.8533,
    "recall5": 0.9467,
    "hit1": 0.88,
    "hit3": 0.92,
    "hit5": 0.96,
    "cityViolations": 0
  },
  {
    "id": "rerank",
    "label": "词面重排",
    "evaluated": 25,
    "recall1": 0.7267,
    "recall3": 0.82,
    "recall5": 0.9267,
    "hit1": 0.84,
    "hit3": 0.92,
    "hit5": 1.0,
    "cityViolations": 0
  },
  {
    "id": "semantic",
    "label": "语义重排",
    "evaluated": 25,
    "recall1": 0.72,
    "recall3": 0.8533,
    "recall5": 0.9467,
    "hit1": 0.84,
    "hit3": 0.92,
    "hit5": 0.96,
    "cityViolations": 0
  }
],
} as const

export const planningEval = [
  {
    "id": "parse",
    "label": "需求解析（真实模型）",
    "passed": 5,
    "total": 5
  },
  {
    "id": "plan",
    "label": "规划样例结构校验",
    "passed": 25,
    "total": 25
  },
  {
    "id": "generate",
    "label": "行程生成（真实模型）",
    "passed": 16,
    "total": 25
  }
] as const

export const perfEval = {
  "generate": {
    "name": "generate",
    "count": 20,
    "p50_s": 42.7,
    "p95_s": 47.9,
    "max_s": 54.9
  },
  "edit": {
    "name": "edit",
    "count": 20,
    "p50_s": 28.1,
    "p95_s": 29.3,
    "max_s": 30.1
  },
  "targets": {
    "generate_p95_s": 60,
    "edit_p95_s": 30
  }
} as const

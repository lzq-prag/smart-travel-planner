"""导出渲染测试：PDF 必须包含中文内容且可被正常解析（离线，不依赖数据库）。"""
from datetime import time

import pymupdf

from app.schemas import TripRequest
from app.services.exporting import render_pdf


def sample_data():
    return {
        "title": "福州 2 天行程",
        "city_code": "350100",
        "revision_no": 1,
        "status": "confirmed",
        "request": TripRequest(city_code="350100", days=2, people=2, budget_fen=300000),
        "activities": [
            (1, 1, "attraction", "三坊七巷", time(9, 0), time(11, 30), 150, "南后街入口进入"),
            (1, 2, "meal", "聚春园", time(12, 0), time(13, 0), 60, None),
        ],
        "budget": [(1, "ticket", 9000, "2 人门票"), (1, "food", 16000, "午餐")],
        "evidence": [("guide", {"title": "福州攻略"})],
        "warnings": ["费用为估算值。"],
    }


def test_render_pdf_contains_chinese_content():
    pdf = render_pdf(sample_data())
    assert pdf.startswith(b"%PDF")
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        text = "".join(page.get_text() for page in doc)
    assert "福州 2 天行程" in text
    assert "三坊七巷" in text
    assert "费用明细" in text
    assert "第 1 页" in text


def test_render_pdf_paginates_long_content():
    data = sample_data()
    data["warnings"] = [f"提示 {index}：" + "内容" * 60 for index in range(40)]
    pdf = render_pdf(data)
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        assert doc.page_count > 1
        assert "第 2 页" in "".join(page.get_text() for page in doc)

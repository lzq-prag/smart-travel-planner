"""F09 导出：把已确认版本渲染成 Markdown、PDF 或 iCalendar 文件并落盘。

存储只记相对路径键（storage_key），下载接口按 key 找文件，不暴露目录结构。
PDF 由服务端用 PyMuPDF 内置简体中文字体渲染，不依赖本机 Office 或外部字体。
"""
import asyncio
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

import pymupdf

from app import revision_store
from app.config import ROOT
from app.errors import ServiceError

EXPORT_DIR = ROOT / "artifacts" / "exports"

CATEGORY_LABEL = {
    "transport": "交通", "stay": "住宿", "food": "餐饮", "ticket": "门票", "other": "其他",
}
KIND_LABEL = {"attraction": "景点", "meal": "餐饮", "stay": "住宿", "free": "自由活动"}

PAGE_WIDTH, PAGE_HEIGHT = 595.28, 841.89  # A4
MARGIN = 48
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
FONT_NAME = "china-s"
BLACK = (0, 0, 0)
MUTED = (0.35, 0.35, 0.35)


def _money(fen: int) -> str:
    return f"{fen / 100:.2f}"


def render_markdown(data: dict) -> str:
    request = data["request"]
    lines = [f"# {data['title']}", ""]
    lines.append(
        f"- 城市：{data['city_code']}　天数：{request.days}　人数：{request.people}　"
        f"预算：¥{_money(request.budget_fen)}"
    )
    if request.start_date:
        lines.append(f"- 出发日期：{request.start_date}")
    if request.preferences:
        lines.append(f"- 偏好：{'、'.join(request.preferences)}")
    lines.extend(["", f"> 版本 {data['revision_no']}（{data['status']}），由智能旅行助手生成，费用为估算值。", ""])

    for day in sorted({row[0] for row in data["activities"]}):
        rows = [row for row in data["activities"] if row[0] == day]
        lines.append(f"## 第 {day} 天")
        lines.append("")
        for _, _, kind, title, start, end, duration, note in rows:
            when = f"{start.strftime('%H:%M')}–{end.strftime('%H:%M')}" if start and end else "全天"
            lines.append(f"- **{when}**　{title}（{KIND_LABEL.get(kind, kind)}，{duration} 分钟）")
            if note:
                lines.append(f"  - {note}")
        lines.append("")

    lines.append("## 费用明细")
    lines.append("")
    lines.append("| 天 | 类别 | 金额（元） | 说明 |")
    lines.append("| --- | --- | --- | --- |")
    for day_index, category, amount, basis in data["budget"]:
        lines.append(f"| {day_index} | {CATEGORY_LABEL.get(category, category)} | "
                     f"{_money(amount)} | {basis} |")
    total = sum(row[2] for row in data["budget"])
    lines.extend(["", f"合计：**¥{_money(total)}**（全体成员）", ""])

    if data["evidence"]:
        lines.append("## 资料来源")
        lines.append("")
        for source_type, snapshot in data["evidence"]:
            label = {"guide": "攻略片段", "map": "地图核验", "estimate": "模型估算", "web": "联网检索"}.get(source_type, source_type)
            title = (snapshot or {}).get("title") or "未命名"
            lines.append(f"- [{label}] {title}")
        lines.append("")

    if data["warnings"]:
        lines.append("## 提示")
        lines.append("")
        lines.extend(f"- {item}" for item in data["warnings"])
        lines.append("")
    return "\n".join(lines)


def _ics_escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n"))


def _fold_line(line: str) -> str:
    parts = []
    current = ""
    size = 0
    for char in line:
        char_size = len(char.encode("utf-8"))
        if size + char_size > 75:
            parts.append(current)
            current = " "
            size = 1
        current += char
        size += char_size
    parts.append(current)
    return "\r\n".join(parts)


def render_ics(data: dict) -> str:
    start_date = data["request"].start_date
    if start_date is None:
        raise ServiceError("VALIDATION_ERROR", "ics export requires a start date")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Travel Planner//Itinerary//CN",
        "CALSCALE:GREGORIAN", "METHOD:PUBLISH", f"X-WR-CALNAME:{_ics_escape(data['title'])}",
        "BEGIN:VTIMEZONE", "TZID:Asia/Shanghai", "BEGIN:STANDARD", "DTSTART:19700101T000000",
        "TZOFFSETFROM:+0800", "TZOFFSETTO:+0800", "TZNAME:CST", "END:STANDARD", "END:VTIMEZONE",
    ]
    for day_index, order_index, kind, title, start, end, duration, note in sorted(
            data["activities"], key=lambda row: (row[0], row[1])):
        day = start_date + timedelta(days=day_index - 1)
        lines.extend(["BEGIN:VEVENT", f"UID:{data['id']}-{day_index}-{order_index}@travel-planner.local",
                      f"DTSTAMP:{stamp}", f"SUMMARY:{_ics_escape(title)}"])
        description = f"{KIND_LABEL.get(kind, kind)} / {duration} 分钟"
        if note:
            description += "\n" + note
        lines.append(f"DESCRIPTION:{_ics_escape(description)}")

        if start is None:
            lines.extend([f"DTSTART;VALUE=DATE:{day:%Y%m%d}",
                          f"DTEND;VALUE=DATE:{day + timedelta(days=1):%Y%m%d}"])
        else:
            starts_at = datetime.combine(day, start)
            if end is not None:
                ends_at = datetime.combine(day, end)
            else:
                last_second = datetime.combine(day, time(23, 59, 59))
                ends_at = min(starts_at + timedelta(minutes=max(duration, 1)), last_second)
                if ends_at <= starts_at:
                    # 23:59:59 开始时，次日零点作为排他的结束边界，不占用次日时间。
                    ends_at = last_second + timedelta(seconds=1)
            lines.extend([f"DTSTART;TZID=Asia/Shanghai:{starts_at:%Y%m%dT%H%M%S}",
                          f"DTEND;TZID=Asia/Shanghai:{ends_at:%Y%m%dT%H%M%S}"])
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold_line(line) for line in lines) + "\r\n"


class _PdfWriter:
    """按行写的极简排版器：自动换行、分页并在页脚标注页码。"""

    def __init__(self):
        self._doc = pymupdf.open()
        self._font = pymupdf.Font(FONT_NAME)
        self._page = None
        self._page_no = 0
        self._y = 0
        self._new_page()

    def _footer(self):
        if self._page is None:
            return
        label = f"第 {self._page_no} 页"
        width = self._font.text_length(label, 9)
        self._page.insert_text(
            (PAGE_WIDTH - MARGIN - width, PAGE_HEIGHT - 28), label,
            fontname=FONT_NAME, fontsize=9, color=MUTED,
        )

    def _new_page(self):
        self._footer()
        self._page = self._doc.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
        self._page.insert_font(fontname=FONT_NAME, fontbuffer=self._font.buffer)
        self._page_no += 1
        self._y = MARGIN

    def _line(self, text: str, size: float, indent: float, color) -> None:
        line_height = size * 1.45
        if self._y + line_height > PAGE_HEIGHT - MARGIN - 14:
            self._new_page()
        self._y += line_height
        self._page.insert_text(
            (MARGIN + indent, self._y), text,
            fontname=FONT_NAME, fontsize=size, color=color,
        )

    def text(self, value, size: float = 10.5, indent: float = 0, color=BLACK, before: float = 0) -> None:
        self._y += before
        limit = CONTENT_WIDTH - indent
        for raw in str(value).split("\n"):
            if not raw:
                self._y += size * 0.6
                continue
            line = ""
            for char in raw:
                if line and self._font.text_length(line + char, size) > limit:
                    self._line(line, size, indent, color)
                    line = char
                else:
                    line += char
            self._line(line, size, indent, color)

    def rule(self) -> None:
        self._y += 6
        if self._y > PAGE_HEIGHT - MARGIN - 20:
            self._new_page()
        self._page.draw_line(
            (MARGIN, self._y), (PAGE_WIDTH - MARGIN, self._y),
            color=(0.8, 0.8, 0.8), width=0.6,
        )
        self._y += 4

    def save(self) -> bytes:
        self._footer()
        return self._doc.tobytes(garbage=4, deflate=True)


def render_pdf(data: dict) -> bytes:
    """渲染 A4 PDF；内容口径与 Markdown 一致。"""
    request = data["request"]
    writer = _PdfWriter()
    writer.text(data["title"], size=20)
    writer.text(
        f"城市：{data['city_code']}    天数：{request.days}    人数：{request.people}    "
        f"预算：¥{_money(request.budget_fen)}",
        size=10, color=MUTED, before=8,
    )
    if request.start_date:
        writer.text(f"出发日期：{request.start_date}", size=10, color=MUTED)
    if request.preferences:
        writer.text(f"偏好：{'、'.join(request.preferences)}", size=10, color=MUTED)
    writer.text(
        f"版本 {data['revision_no']}（{data['status']}），由智能旅行助手生成，费用为估算值。",
        size=9, color=MUTED, before=10,
    )
    writer.rule()

    for day in sorted({row[0] for row in data["activities"]}):
        rows = [row for row in data["activities"] if row[0] == day]
        writer.text(f"第 {day} 天", size=14, before=14)
        for _, _, kind, title, start, end, duration, note in rows:
            when = f"{start.strftime('%H:%M')}–{end.strftime('%H:%M')}" if start and end else "全天"
            writer.text(
                f"{when}    {title}（{KIND_LABEL.get(kind, kind)}，{duration} 分钟）",
                size=10.5, before=5,
            )
            if note:
                writer.text(note, size=9.5, indent=14, color=MUTED)

    writer.text("费用明细", size=14, before=18)
    writer.text("天    类别    金额（元）    说明", size=9.5, color=MUTED, before=6)
    for day_index, category, amount, basis in data["budget"]:
        writer.text(
            f"{day_index}    {CATEGORY_LABEL.get(category, category)}    ¥{_money(amount)}    {basis}",
            size=10, indent=4,
        )
    total = sum(row[2] for row in data["budget"])
    writer.text(f"合计：¥{_money(total)}（全体成员）", size=11, before=8)

    if data["evidence"]:
        writer.text("资料来源", size=14, before=18)
        for source_type, snapshot in data["evidence"]:
            label = {"guide": "攻略片段", "map": "地图核验", "estimate": "模型估算", "web": "联网检索"}.get(source_type, source_type)
            title = (snapshot or {}).get("title") or "未命名"
            writer.text(f"· [{label}] {title}", size=10, indent=4)

    if data["warnings"]:
        writer.text("提示", size=14, before=18)
        for item in data["warnings"]:
            writer.text(f"· {item}", size=10, indent=4)
    return writer.save()


def _publish(export_id: str, content: bytes, suffix: str, job_id: str, attempt: int) -> str:
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = EXPORT_DIR / f"{export_id}.{suffix}"
    with NamedTemporaryFile(dir=EXPORT_DIR, suffix=".tmp", delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(content)
        except OSError:
            file.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
        revision_store.mark_export_ready(export_id, path.name, job_id=job_id, attempt=attempt)
    except Exception:
        temporary.unlink(missing_ok=True)
        path.unlink(missing_ok=True)
        raise
    return path.name


async def run_export(payload: dict, on_stage, owner_user_id: str, *, job_id: str, attempt: int = 1) -> dict:
    export_id = payload["export_id"]
    revision_id = payload["revision_id"]
    export_format = payload.get("format") or "markdown"
    on_stage("render")
    data = await asyncio.to_thread(revision_store.load_revision_full, owner_user_id,
                                   payload["itinerary_id"], revision_id)
    if export_format == "pdf":
        content = await asyncio.to_thread(render_pdf, data)
        suffix = "pdf"
    elif export_format == "ics":
        content = render_ics(data).encode("utf-8")
        suffix = "ics"
    else:
        content = render_markdown(data).encode("utf-8")
        suffix = "md"
    storage_key = await asyncio.to_thread(_publish, export_id, content, suffix, job_id, attempt)
    return {"export_id": export_id, "storage_key": storage_key}


def resolve_path(storage_key: str) -> Path:
    return EXPORT_DIR / storage_key

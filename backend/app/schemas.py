from datetime import date, datetime, time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictObject(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TripRequest(StrictObject):
    city_code: str = Field(pattern=r"^\d{6}$")
    start_date: date | None = None
    days: int = Field(ge=1, le=5)
    people: int = Field(ge=1, le=6)
    budget_fen: int = Field(gt=0, le=100000000)
    currency: Literal["CNY"] = "CNY"
    excluded_costs: list[Literal["intercity_transport"]] = Field(default_factory=lambda: ["intercity_transport"])
    preferences: list[str] = Field(default_factory=list, max_length=10)
    pace: Literal["relaxed", "normal", "intensive"] = "normal"
    notes: str = Field(default="", max_length=1000)


class ParsedFields(StrictObject):
    city_code: str | None = Field(default=None, pattern=r"^\d{6}$")
    start_date: date | None = None
    days: int | None = Field(default=None, ge=1, le=5)
    people: int | None = Field(default=None, ge=1, le=6)
    budget_fen: int | None = Field(default=None, gt=0, le=100000000)
    currency: Literal["CNY"] = "CNY"
    excluded_costs: list[Literal["intercity_transport"]] = Field(default_factory=lambda: ["intercity_transport"])
    preferences: list[str] = Field(default_factory=list, max_length=10)
    pace: Literal["relaxed", "normal", "intensive"] | None = None
    notes: str = Field(default="", max_length=1000)


class Conflict(StrictObject):
    field: str
    message: str


class ParsedRequirements(StrictObject):
    fields: ParsedFields
    missing_fields: list[str]
    conflicts: list[Conflict]

    @model_validator(mode="after")
    def consistent_missing_fields(self):
        required = ("city_code", "days", "people", "budget_fen")
        expected = {field for field in required if getattr(self.fields, field) is None}
        if set(self.missing_fields) != expected or len(self.missing_fields) != len(expected):
            raise ValueError("Missing fields must reflect the actual required fields")
        return self


class Activity(StrictObject):
    activity_key: str = Field(min_length=1)
    day_index: int = Field(ge=1, le=5)
    order_index: int = Field(ge=1)
    kind: Literal["attraction", "meal", "stay", "free"]
    title: str = Field(min_length=1)
    poi_id: str | None = None
    # 当天本地时刻，不带时区；只用于同日顺序与冲突检查（设计文档 7.1/7.5）。
    start_time: time | None = None
    end_time: time | None = None
    duration_min: int = Field(gt=0, le=1440)
    evidence_ids: list[str]
    transport_note: str

    @model_validator(mode="after")
    def consistent_time_range(self):
        """设计文档 9.4：attraction/meal/free 必须有起止时间且时长等于差值；
        stay 起止均为 null，duration_min 仅表示入住安排时长；不允许跨午夜。"""
        if self.kind == "stay":
            if self.start_time is not None or self.end_time is not None:
                raise ValueError("Stay must not carry start or end time")
            return self
        if self.start_time is None or self.end_time is None:
            raise ValueError("Attraction, meal and free require start and end time")
        if self.end_time <= self.start_time:
            raise ValueError("End time must be after start time")
        span = (datetime.combine(date.min, self.end_time) - datetime.combine(date.min, self.start_time))
        if span.total_seconds() // 60 != self.duration_min:
            raise ValueError("duration_min must equal the time range")
        return self


class BudgetItem(StrictObject):
    day_index: int = Field(ge=1, le=5)
    activity_key: str | None = None
    category: Literal["transport", "stay", "food", "ticket", "other"]
    amount_fen: int = Field(ge=0)
    basis: str = Field(min_length=1)


class Plan(StrictObject):
    activities: list[Activity] = Field(min_length=1)
    budget_items: list[BudgetItem]
    warnings: list[str]

    @model_validator(mode="after")
    def unique_activity_keys(self):
        keys = [a.activity_key for a in self.activities]
        if len(keys) != len(set(keys)):
            raise ValueError("Duplicate activity keys")
        positions = [(a.day_index, a.order_index) for a in self.activities]
        if len(positions) != len(set(positions)):
            raise ValueError("Duplicate activity position")
        for b in self.budget_items:
            if b.activity_key is not None and b.activity_key not in keys:
                raise ValueError("Unknown budget activity")
        return self


class EditCandidate(StrictObject):
    plan: Plan
    changed_activity_keys: list[str]
    summary: str = Field(min_length=1)


class DayEditResult(StrictObject):
    replan_required: bool
    plan: Plan | None
    summary: str = Field(min_length=1)

    def repair_hint(self) -> str | None:
        if self.replan_required or self.plan is None:
            return None
        activities = {a.activity_key: a for a in self.plan.activities}
        categories = {"attraction": {"ticket", "other"}, "meal": {"food", "other"},
                      "stay": {"stay", "other"}, "free": {"other"}}
        for item in self.plan.budget_items:
            if item.activity_key is None:
                continue
            activity = activities[item.activity_key]
            if item.day_index != activity.day_index or item.category not in categories[activity.kind]:
                return ("费用项与活动的天数或类别不匹配。逐项核对activity_key、day_index与kind："
                        "attraction用ticket、meal用food、stay用stay、free用other；"
                        "交通费activity_key设为null。重新返回完整目标日，保留锁定活动。")
        return None

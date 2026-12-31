"""内部数据模型：作息节次、课程、普通考试。

所有导入格式最终都归一到这三个不可变数据类，界面和业务逻辑只依赖它们。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Mapping

from .parsing import (
    ParseError,
    parse_date,
    parse_period,
    parse_time,
    parse_weekday,
    weekday_name,
)


@dataclass(frozen=True)
class PeriodTime:
    """一天中的某一节课的作息时间。"""

    period: int
    start: str
    end: str

    def __post_init__(self) -> None:
        period = int(parse_period(self.period))
        start = parse_time(self.start)
        end = parse_time(self.end)
        if start >= end:
            raise ValueError(f"第{period}节的结束时间必须晚于开始时间（{start}–{end}）")
        object.__setattr__(self, "period", period)
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)

    @property
    def label(self) -> str:
        return f"第{self.period}节"

    def to_dict(self) -> dict[str, Any]:
        return {"period": self.period, "start": self.start, "end": self.end}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "PeriodTime":
        if not isinstance(data, Mapping):
            raise ValueError("作息时间条目必须是对象")
        period = data.get("period", data.get("节次"))
        start = data.get("start", data.get("开始时间", data.get("开始")))
        end = data.get("end", data.get("结束时间", data.get("结束", data.get("下课时间"))))
        return cls(period=period, start=start, end=end)


@dataclass(frozen=True)
class Course:
    """一周内的一门课程。weekday 采用 ISO 编号：1=周一 … 7=周日。"""

    weekday: int
    period: int
    name: str
    start: str
    end: str

    def __post_init__(self) -> None:
        weekday = parse_weekday(self.weekday)
        period = parse_period(self.period)
        name = " ".join(str(self.name or "").replace("\u3000", " ").split())
        if not name:
            raise ValueError("课程名称不能为空")
        start = parse_time(self.start)
        end = parse_time(self.end)
        if start >= end:
            raise ValueError(f"课程“{name}”的结束时间必须晚于开始时间（{start}–{end}）")
        object.__setattr__(self, "weekday", weekday)
        object.__setattr__(self, "period", period)
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)

    @property
    def weekday_name(self) -> str:
        return weekday_name(self.weekday)

    @property
    def period_label(self) -> str:
        return f"第{self.period}节"

    @property
    def time_range(self) -> str:
        return f"{self.start}–{self.end}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "weekday": self.weekday,
            "period": self.period,
            "name": self.name,
            "start": self.start,
            "end": self.end,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Course":
        if not isinstance(data, Mapping):
            raise ValueError("课程条目必须是对象")
        weekday = data.get("weekday", data.get("星期", data.get("周几", data.get("day"))))
        period = data.get("period", data.get("节次", data.get("节")))
        name = data.get("name", data.get("课程", data.get("课程名", data.get("课程名称", data.get("course")))))
        start = data.get("start", data.get("开始时间", data.get("开始")))
        end = data.get("end", data.get("结束时间", data.get("结束")))
        if name is None:
            raise ValueError("课程名称不能为空")
        return cls(weekday=weekday, period=period, name=str(name), start=start, end=end)


@dataclass(frozen=True)
class Exam:
    """普通考试：只保存名称和日期；高考不进入此列表。"""

    name: str
    date: date

    def __post_init__(self) -> None:
        name = " ".join(str(self.name or "").split())
        if not name:
            raise ValueError("考试名称不能为空")
        if not isinstance(self.date, date):
            parsed = parse_date(self.date)
        elif isinstance(self.date, datetime):
            parsed = self.date.date()
        else:
            parsed = self.date
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "date", parsed)

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "date": self.date.isoformat()}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Exam":
        if not isinstance(data, Mapping):
            raise ValueError("考试条目必须是对象")
        name = data.get("name", data.get("考试名称", data.get("名称")))
        value = data.get("date", data.get("考试日期", data.get("日期")))
        return cls(name=name, date=parse_date(value))


__all__ = ["Course", "Exam", "ParseError", "PeriodTime"]

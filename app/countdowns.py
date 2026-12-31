"""普通考试与高考倒计时。高考规则动态计算，不写死年份。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable, Sequence

from .models import Exam
from .parsing import format_date_cn, weekday_name

GAOKAO_START_MONTH = 6
GAOKAO_START_DAY = 7
DEFAULT_GAOKAO_END_MONTH = 6
DEFAULT_GAOKAO_END_DAY = 10


@dataclass(frozen=True)
class ExamCountdown:
    exam: Exam | None
    days: int | None
    is_today: bool
    text: str
    detail: str
    same_day_count: int = 0


@dataclass(frozen=True)
class GaokaoCountdown:
    status: str  # "before" 或 "ongoing"
    days: int | None  # 进行中时为 None
    start: date
    end: date
    target_year: int
    text: str
    detail: str


def upcoming_exams(exams: Iterable[Exam], today: date) -> list[Exam]:
    """过滤已过期考试，按日期升序、名称排序。"""
    result = [exam for exam in exams if exam.date >= today]
    result.sort(key=lambda e: (e.date, e.name))
    return result


def exam_countdown(exams: Sequence[Exam], today: date) -> ExamCountdown:
    """计算最近一场普通考试倒计时。"""
    upcoming = upcoming_exams(exams, today)
    if not upcoming:
        return ExamCountdown(None, None, False, "暂无考试安排", "可在设置中导入或添加考试", 0)

    nearest = upcoming[0]
    same_day_count = sum(1 for e in upcoming if e.date == nearest.date)
    days = (nearest.date - today).days
    suffix = f" 等{same_day_count}场" if same_day_count > 1 else ""
    if days == 0:
        return ExamCountdown(
            nearest,
            0,
            True,
            "今天",
            f"{nearest.name}{suffix} · 今天",
            same_day_count,
        )
    date_text = f"{format_date_cn(nearest.date)}（{weekday_name(nearest.date.isoweekday())}）"
    return ExamCountdown(
        nearest,
        days,
        False,
        f"距下一次普通考试还有 {days} 天",
        f"{nearest.name}{suffix} · {date_text}",
        same_day_count,
    )


def gaokao_countdown(
    today: date,
    end_month: int = DEFAULT_GAOKAO_END_MONTH,
    end_day: int = DEFAULT_GAOKAO_END_DAY,
) -> GaokaoCountdown:
    """按“每年 6 月 7 日开始、结束日可配置”的规则计算高考倒计时。

    - 开始前：倒计时到今年 6 月 7 日；
    - 6 月 7 日至结束日（含）：显示“高考进行中”；
    - 结束后：自动计算下一年 6 月 7 日。
    """
    try:
        end_month, end_day = int(end_month), int(end_day)
    except (TypeError, ValueError) as exc:
        raise ValueError("高考结束日格式无效") from exc
    if not (1 <= end_month <= 12):
        raise ValueError("高考结束月份必须在 1–12 之间")
    # 用闰年校验 2 月 29 日之类的组合
    try:
        date(2028, end_month, end_day)
    except ValueError as exc:
        raise ValueError(f"高考结束日无效：{end_month} 月 {end_day} 日") from exc
    if (end_month, end_day) < (GAOKAO_START_MONTH, GAOKAO_START_DAY):
        raise ValueError("高考结束日不能早于 6 月 7 日")

    year_start = date(today.year, GAOKAO_START_MONTH, GAOKAO_START_DAY)
    year_end = date(today.year, end_month, end_day)
    date_range = f"6月{GAOKAO_START_DAY}日—{end_month}月{end_day}日"

    if today < year_start:
        days = (year_start - today).days
        return GaokaoCountdown(
            "before", days, year_start, year_end, today.year,
            f"距高考还有 {days} 天",
            f"{today.year}年高考 · {date_range}",
        )
    if today <= year_end:
        return GaokaoCountdown(
            "ongoing", None, year_start, year_end, today.year,
            "高考进行中",
            f"{today.year}年高考 · {date_range}",
        )

    next_year = today.year + 1
    next_start = date(next_year, GAOKAO_START_MONTH, GAOKAO_START_DAY)
    next_end = date(next_year, end_month, end_day)
    days = (next_start - today).days
    return GaokaoCountdown(
        "before", days, next_start, next_end, next_year,
        f"距高考还有 {days} 天",
        f"{next_year}年高考 · {date_range}",
    )


def exam_import_summary(exams: Iterable[Exam], today: date) -> tuple[list[Exam], int]:
    """给导入流程使用：返回（未过期考试列表, 已过期数量）。"""
    all_exams = list(exams)
    future = upcoming_exams(all_exams, today)
    return future, len(all_exams) - len(future)


__all__ = [
    "ExamCountdown",
    "GaokaoCountdown",
    "exam_countdown",
    "exam_import_summary",
    "gaokao_countdown",
    "upcoming_exams",
]

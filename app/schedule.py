"""课表查询：当前课程、下一节课程，以及按时间匹配最近课程。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Iterable, Sequence

from .models import Course
from .parsing import time_to_minutes, weekday_name


@dataclass(frozen=True)
class CourseStatus:
    """某一时刻的课程状态。"""

    current: Course | None
    current_end: datetime | None
    next_course: Course | None
    next_start: datetime | None
    next_day_offset: int | None


def courses_on_weekday(courses: Iterable[Course], weekday: int) -> list[Course]:
    """返回某星期的课程，按开始时间、节次排序。"""
    result = [c for c in courses if c.weekday == weekday]
    result.sort(key=lambda c: (c.start, c.end, c.period, c.name))
    return result


def _day_offset_label(offset: int, target: date) -> str:
    if offset == 0:
        return "今天"
    if offset == 1:
        return "明天"
    return weekday_name(target.isoweekday())


def get_course_status(now: datetime, courses: Sequence[Course]) -> CourseStatus:
    """计算当前课程与下一节课程。

    - 当前课程：同一星期、``开始 <= 当前 < 结束``；若时间重叠取开始最晚的一节。
    - 下一节：从今天剩余课程开始找，最远向后找 7 天，因此周五晚上也能看到周一第一节。
    """
    if not courses:
        return CourseStatus(None, None, None, None, None)

    now_t = now.time().replace(second=0, microsecond=0)
    today_courses = courses_on_weekday(courses, now.isoweekday())

    active: list[Course] = []
    for course in today_courses:
        start_m, end_m = time_to_minutes(course.start), time_to_minutes(course.end)
        now_m = now_t.hour * 60 + now_t.minute
        if start_m <= now_m < end_m:
            active.append(course)
    current: Course | None = None
    current_end: datetime | None = None
    if active:
        active.sort(key=lambda c: (c.start, c.period))
        current = active[-1]
        current_end = datetime.combine(now.date(), time.fromisoformat(current.end))

    next_course: Course | None = None
    next_start: datetime | None = None
    next_offset: int | None = None
    for offset in range(0, 8):
        target_date = now.date() + timedelta(days=offset)
        day_courses = courses_on_weekday(courses, target_date.isoweekday())
        for course in day_courses:
            start_dt = datetime.combine(target_date, time.fromisoformat(course.start))
            if offset == 0 and start_dt <= now.replace(second=0, microsecond=0):
                continue
            next_course = course
            next_start = start_dt
            next_offset = offset
            break
        if next_course is not None:
            break

    return CourseStatus(current, current_end, next_course, next_start, next_offset)


def course_day_label(now: datetime, day_offset: int) -> str:
    target = now.date() + timedelta(days=day_offset)
    return _day_offset_label(day_offset, target)


def match_course_by_time(dt: datetime, courses: Sequence[Course]) -> Course | None:
    """为照片时间匹配课程（仅在该星期的课程中匹配）。

    1. 优先匹配 ``开始 <= dt <= 结束`` 的课程，重叠时取开始最晚的一节；
    2. 匹配不到时，取到课程时间区间距离最近的一节；
    3. 当天没有任何课程则返回 None（归入“未匹配课程”）。
    """
    day_courses = courses_on_weekday(courses, dt.isoweekday())
    if not day_courses:
        return None

    target = dt.time()
    containing: list[Course] = []
    for course in day_courses:
        if course.start <= target.isoformat(timespec="minutes")[:5] <= course.end:
            containing.append(course)
    if containing:
        containing.sort(key=lambda c: (c.start, c.period))
        return containing[-1]

    def distance(course: Course) -> tuple[int, str, int]:
        c_start = datetime.combine(dt.date(), time.fromisoformat(course.start))
        c_end = datetime.combine(dt.date(), time.fromisoformat(course.end))
        if dt < c_start:
            seconds = int((c_start - dt).total_seconds())
        elif dt > c_end:
            seconds = int((dt - c_end).total_seconds())
        else:  # pragma: no cover - 上面包含匹配已覆盖，保留兜底
            seconds = 0
        return seconds, course.start, course.period

    return min(day_courses, key=distance)

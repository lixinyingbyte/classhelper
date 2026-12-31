"""ICS 日历课表解析。

支持：
- 每周重复事件（``RRULE:FREQ=WEEKLY;BYDAY=MO,TU,...``）；
- 单次事件（按其 DTSTART 的星期导入为每周课程，并给出提示）；
- UTC（结尾 Z）、TZID 与本地 naive 时间。

不支持的内容（非每周重复规则、全天事件、RECURRENCE-ID 覆盖项）会跳过并给出明确原因。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable
from zoneinfo import ZoneInfo

from ..models import PeriodTime
from ..parsing import ParseError, parse_time, weekday_name
from .common import ImportFailure, ScheduleImportData

ICS_DAY_CODES = {"MO": 1, "TU": 2, "WE": 3, "TH": 4, "FR": 5, "SA": 6, "SU": 7}
_TIME_TOLERANCE_START = 5
_TIME_TOLERANCE_END = 10


@dataclass(frozen=True)
class _RawEvent:
    weekday: int
    name: str
    start: str
    end: str


def _unfold_lines(text: str) -> list[str]:
    """处理 ICS 折行：行首为空格或制表符时接到上一行。"""
    physical = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    unfolded: list[str] = []
    for line in physical:
        if line.startswith((" ", "\t")) and unfolded:
            unfolded[-1] += line[1:]
        else:
            unfolded.append(line)
    return unfolded


def _split_property(line: str) -> tuple[str, dict[str, str], str] | None:
    head, sep, value = line.partition(":")
    if not sep:
        return None
    parts = head.split(";")
    name = parts[0].strip().upper()
    params: dict[str, str] = {}
    for part in parts[1:]:
        if "=" in part:
            key, val = part.split("=", 1)
            params[key.strip().upper()] = val.strip().strip('"')
    return name, params, value.strip()


def _unescape_text(value: str) -> str:
    value = value.replace("\\N", " ").replace("\\n", " ")
    value = value.replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")
    return " ".join(value.split())


def _parse_ics_datetime(params: dict[str, str], value: str, default_tzid: str = "") -> datetime:
    """把 ICS 时间转换为本地 naive datetime。"""
    raw = value.strip()
    if params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", raw):
        raise ValueError("全天事件（没有具体上下课时间）")
    local_tz = datetime.now().astimezone().tzinfo
    if raw.endswith("Z"):
        for pattern in ("%Y%m%dT%H%M%SZ", "%Y%m%dT%H%MZ"):
            try:
                dt = datetime.strptime(raw, pattern).replace(tzinfo=timezone.utc)
                return dt.astimezone(local_tz).replace(tzinfo=None)
            except ValueError:
                continue
        raise ValueError(f"无法识别的 UTC 时间：{raw}")
    parsed: datetime | None = None
    for pattern in ("%Y%m%dT%H%M%S", "%Y%m%dT%H%M", "%Y%m%d"):
        try:
            parsed = datetime.strptime(raw, pattern)
            break
        except ValueError:
            continue
    if parsed is None:
        raise ValueError(f"无法识别的时间：{raw}")
    tzid = params.get("TZID") or default_tzid
    if tzid:
        try:
            zone = ZoneInfo(tzid)
            return parsed.replace(tzinfo=zone).astimezone(local_tz).replace(tzinfo=None)
        except Exception:  # noqa: BLE001 - 缺少 tzdata 或未知时区时按本地时间处理
            pass
    return parsed


def _parse_duration_minutes(value: str) -> int | None:
    match = re.fullmatch(r"P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value.strip().upper())
    if not match:
        return None
    weeks, days, hours, minutes, _seconds = (int(x or 0) for x in match.groups())
    total = weeks * 7 * 24 * 60 + days * 24 * 60 + hours * 60 + minutes
    return total if total > 0 else None


def _parse_until(value: str) -> datetime | None:
    raw = value.strip().upper()
    if raw.endswith("Z"):
        raw = raw[:-1]
    for pattern, end_of_day in (("%Y%m%dT%H%M%S", False), ("%Y%m%d", True), ("%Y%m%dT%H%M", False)):
        try:
            dt = datetime.strptime(raw, pattern)
            if end_of_day:
                dt = dt.replace(hour=23, minute=59, second=59)
            return dt
        except ValueError:
            continue
    return None


def _match_period(start: str, end: str, periods: Iterable[PeriodTime]) -> int | None:
    """在已有作息表中按开始/结束时间就近匹配节次。"""
    start_m = int(parse_time(start)[:2]) * 60 + int(parse_time(start)[3:])
    end_m = int(parse_time(end)[:2]) * 60 + int(parse_time(end)[3:])
    best: tuple[int, int] | None = None
    for item in periods:
        p_start = int(item.start[:2]) * 60 + int(item.start[3:])
        p_end = int(item.end[:2]) * 60 + int(item.end[3:])
        ds, de = abs(p_start - start_m), abs(p_end - end_m)
        if ds <= _TIME_TOLERANCE_START and de <= _TIME_TOLERANCE_END:
            score = ds + de
            if best is None or score < best[0]:
                best = (score, item.period)
    return best[1] if best else None


def load_ics_schedule(
    text: str,
    source_path: str = "",
    existing_periods: dict[int, PeriodTime] | None = None,
    today: datetime | None = None,
) -> ScheduleImportData:
    """解析 ICS 文本并合并到现有作息表。"""
    base_periods = dict(existing_periods or {})
    now = today or datetime.now()
    errors: list[str] = []
    warnings: list[str] = []
    raw_events: list[_RawEvent] = []

    events: list[dict[str, tuple[dict[str, str], str]]] = []
    current: dict[str, tuple[dict[str, str], str]] | None = None
    default_tzid = ""
    alarm_depth = 0

    for raw_line in _unfold_lines(text):
        line = raw_line.strip()
        if not line:
            continue
        upper = line.upper()
        if upper == "BEGIN:VEVENT":
            current = {}
            alarm_depth = 0
            continue
        if upper == "END:VEVENT":
            if current is not None:
                events.append(current)
            current = None
            alarm_depth = 0
            continue
        if current is not None:
            if upper == "BEGIN:VALARM":
                alarm_depth += 1
                continue
            if upper == "END:VALARM":
                alarm_depth = max(0, alarm_depth - 1)
                continue
            if alarm_depth > 0:
                continue
        prop = _split_property(line)
        if prop is None:
            continue
        name, params, value = prop
        if current is None:
            if name == "X-WR-TIMEZONE":
                default_tzid = value
            continue
        if name in ("DTSTART", "DTEND", "SUMMARY", "RRULE", "DURATION", "STATUS", "RECURRENCE-ID"):
            current[name] = (params, value)

    if not events:
        raise ImportFailure("ICS 文件中没有找到任何 VEVENT 事件")

    for index, event in enumerate(events, 1):
        label = f"第 {index} 个事件"
        if "DTSTART" not in event:
            errors.append(f"{label}：缺少 DTSTART 开始时间，已跳过")
            continue
        status = event.get("STATUS", ({}, ""))[1].upper()
        if status == "CANCELLED":
            warnings.append(f"{label}：事件已取消（STATUS:CANCELLED），已跳过")
            continue
        if "RECURRENCE-ID" in event:
            warnings.append(f"{label}：单独调整的重复事件实例（RECURRENCE-ID）暂不支持，已跳过")
            continue
        if "SUMMARY" not in event:
            errors.append(f"{label}：缺少 SUMMARY 课程名称，已跳过")
            continue
        name = _unescape_text(event["SUMMARY"][1])
        if not name:
            errors.append(f"{label}：SUMMARY 课程名称为空，已跳过")
            continue
        label = f"事件“{name}”"

        try:
            start_dt = _parse_ics_datetime(*event["DTSTART"], default_tzid)
        except ValueError as exc:
            errors.append(f"{label}：{exc}，已跳过")
            continue

        try:
            if "DTEND" in event:
                end_dt = _parse_ics_datetime(*event["DTEND"], default_tzid)
            elif "DURATION" in event:
                minutes = _parse_duration_minutes(event["DURATION"][1])
                if minutes is None:
                    raise ValueError("DURATION 格式无法识别")
                from datetime import timedelta

                end_dt = start_dt + timedelta(minutes=minutes)
            else:
                raise ValueError("缺少 DTEND 结束时间")
            if end_dt.date() != start_dt.date():
                raise ValueError("课程跨天，暂不支持")
            start, end = start_dt.strftime("%H:%M"), end_dt.strftime("%H:%M")
            if start >= end:
                raise ValueError(f"结束时间 {end} 必须晚于开始时间 {start}")
        except ValueError as exc:
            errors.append(f"{label}：{exc}，已跳过")
            continue

        rrule = event.get("RRULE")
        if rrule:
            rule = {}
            for part in rrule[1].split(";"):
                if "=" in part:
                    key, val = part.split("=", 1)
                    rule[key.strip().upper()] = val.strip().upper()
            freq = rule.get("FREQ", "")
            if freq != "WEEKLY":
                errors.append(f"{label}：仅支持每周重复（FREQ=WEEKLY）的课表，当前为 {freq or '空'}，已跳过")
                continue
            until = _parse_until(rule["UNTIL"]) if "UNTIL" in rule else None
            if until is not None and until < now:
                warnings.append(f"{label}：重复规则已于 {until:%Y-%m-%d} 结束，已跳过")
                continue
            weekdays: list[int] = []
            for token in rule.get("BYDAY", "").split(","):
                code = re.sub(r"^[+-]?\d+", "", token.strip())
                if code in ICS_DAY_CODES and ICS_DAY_CODES[code] not in weekdays:
                    weekdays.append(ICS_DAY_CODES[code])
            if not weekdays:
                weekdays = [start_dt.isoweekday()]
        else:
            weekdays = [start_dt.isoweekday()]
            warnings.append(f"{label}：不是每周重复事件，按每周{weekday_name(weekdays[0])}导入")

        for weekday in weekdays:
            raw_events.append(_RawEvent(weekday, name, start, end))

    if not raw_events:
        raise ImportFailure("ICS 文件中没有可用的课程事件", errors)

    # 先匹配已有作息表；匹配不上的时间按钟点顺序分配新节次，保证节次与时间顺序一致
    periods = dict(base_periods)
    existing_list = list(periods.values())
    unmatched_pairs = sorted({
        (item.start, item.end)
        for item in raw_events
        if _match_period(item.start, item.end, existing_list) is None
    })
    next_period = max(periods, default=0) + 1
    pair_to_period: dict[tuple[str, str], int] = {}
    for pair in unmatched_pairs:
        pair_to_period[pair] = next_period
        periods[next_period] = PeriodTime(next_period, pair[0], pair[1])
        next_period += 1

    courses = []
    seen: set[tuple[int, int, str, str, str]] = set()
    used_new_period = False
    for item in raw_events:
        period = _match_period(item.start, item.end, existing_list)
        if period is None:
            period = pair_to_period[(item.start, item.end)]
            used_new_period = True
        key = (item.weekday, period, item.name, item.start, item.end)
        if key in seen:
            continue
        seen.add(key)
        from ..models import Course

        courses.append(Course(item.weekday, period, item.name, item.start, item.end))

    courses.sort(key=lambda c: (c.weekday, c.start, c.period, c.name))
    if used_new_period:
        warnings.append("部分 ICS 课程时间未能匹配已有作息表，已按时间顺序自动分配新节次，可在“课表”页核对作息时间。")

    return ScheduleImportData(
        courses=courses,
        periods=periods,
        errors=errors,
        warnings=warnings,
        source_path=source_path,
        source_type="ics",
    )


__all__ = ["load_ics_schedule"]

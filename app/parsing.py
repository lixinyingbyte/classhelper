"""基础解析工具：星期、节次、时间、日期。

导入器和 GUI 共用这里的解析规则，保证“周一 / 星期一 / 1 / Mon”等写法
在不同文件格式中行为一致。解析失败统一抛出 ``ParseError``，错误信息可直接展示给用户。
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, time, timedelta
from typing import Any


class ParseError(ValueError):
    """字段格式无法识别。"""


WEEKDAY_NAMES = {
    1: "周一",
    2: "周二",
    3: "周三",
    4: "周四",
    5: "周五",
    6: "周六",
    7: "周日",
}

_WEEKDAY_ALIASES = {
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "日": 7,
    "天": 7,
    "mon": 1,
    "monday": 1,
    "tue": 2,
    "tues": 2,
    "tuesday": 2,
    "wed": 3,
    "wednesday": 3,
    "thu": 4,
    "thur": 4,
    "thurs": 4,
    "thursday": 4,
    "fri": 5,
    "friday": 5,
    "sat": 6,
    "saturday": 6,
    "sun": 7,
    "sunday": 7,
}

_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def weekday_name(weekday: int) -> str:
    return WEEKDAY_NAMES.get(int(weekday), f"周{weekday}")


def _text(value: Any) -> str:
    if value is None:
        return ""
    return unicodedata.normalize("NFKC", str(value)).strip()


def parse_weekday(value: Any) -> int:
    """把星期写法转换成 ISO 星期（1=周一 … 7=周日）。"""
    if isinstance(value, bool) or value is None:
        raise ParseError(f"无法识别的星期：{value!r}")
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not value.is_integer():
            raise ParseError(f"无法识别的星期：{value!r}")
        number = int(value)
        if 1 <= number <= 7:
            return number
        raise ParseError(f"星期必须在 1–7 之间，当前为：{value!r}")

    raw = _text(value).lower().replace(" ", "")
    if not raw:
        raise ParseError("星期为空")
    # 去除常见前缀，如“周一”“星期一”“礼拜一”
    for prefix in ("星期", "礼拜", "周"):
        if raw.startswith(prefix):
            raw = raw[len(prefix):]
            break
    if raw.isdigit():
        number = int(raw)
        if 1 <= number <= 7:
            return number
        raise ParseError(f"星期必须在 1–7 之间，当前为：{value!r}")
    if raw in _WEEKDAY_ALIASES:
        return _WEEKDAY_ALIASES[raw]
    raise ParseError(f"无法识别的星期：{value!r}（可用：周一…周日、1–7、Mon…Sun）")


def _cn_to_int(text: str) -> int | None:
    """解析 1–99 的简单中文数字，如 十、十一、二十三。"""
    if not text or any(ch not in _CN_DIGITS and ch != "十" for ch in text):
        return None
    if "十" not in text:
        value = 0
        for ch in text:
            value = value * 10 + _CN_DIGITS[ch]
        return value
    if text.count("十") != 1:
        return None
    left, right = text.split("十", 1)
    tens = _CN_DIGITS.get(left, 1) if left else 1
    ones = _CN_DIGITS.get(right, 0) if right else 0
    if left and left not in _CN_DIGITS:
        return None
    if right and right not in _CN_DIGITS:
        return None
    return tens * 10 + ones


def parse_period(value: Any) -> int:
    """把节次写法转换成正整数，如 1、'第1节'、'第一节'。"""
    if isinstance(value, bool) or value is None:
        raise ParseError(f"无法识别的节次：{value!r}")
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not value.is_integer():
            raise ParseError(f"节次必须为整数：{value!r}")
        number = int(value)
        if number >= 1:
            return number
        raise ParseError(f"节次必须大于 0：{value!r}")

    raw = _text(value).lower().replace(" ", "")
    raw = re.sub(r"^第", "", raw)
    raw = re.sub(r"(节课时|节|课时|课)$", "", raw)
    raw = re.sub(r"^period", "", raw)
    if raw.isdigit():
        number = int(raw)
        if number >= 1:
            return number
        raise ParseError(f"节次必须大于 0：{value!r}")
    converted = _cn_to_int(raw)
    if converted is not None and converted >= 1:
        return converted
    raise ParseError(f"无法识别的节次：{value!r}（可用：1、第1节、第一节）")


def _time_from_minutes(total_minutes: int) -> str:
    total_minutes %= 24 * 60
    return f"{total_minutes // 60:02d}:{total_minutes % 60:02d}"


def parse_time(value: Any) -> str:
    """解析时间并返回规范的 ``HH:MM`` 字符串。"""
    if isinstance(value, bool) or value is None:
        raise ParseError(f"无法识别的时间：{value!r}")
    if isinstance(value, datetime):
        return value.strftime("%H:%M")
    if isinstance(value, time):
        return value.strftime("%H:%M")
    if isinstance(value, (int, float)):
        number = float(value)
        # Excel 时间单元格常被读成 0–1 之间的小数（一天的比例）
        if 0 <= number < 1:
            return _time_from_minutes(int(round(number * 24 * 60)))
        if number.is_integer() and 0 <= number <= 2359:
            number = int(number)
            hour, minute = divmod(number, 100)
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                return f"{hour:02d}:{minute:02d}"
        raise ParseError(f"无法识别的时间：{value!r}（示例：08:00）")

    raw = _text(value).lower()
    if not raw:
        raise ParseError("时间为空")
    match = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", raw)
    if match:
        hour, minute = int(match.group(1)), int(match.group(2))
        second = int(match.group(3) or 0)
        if 0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59:
            return f"{hour:02d}:{minute:02d}"
        raise ParseError(f"时间超出范围：{value!r}")
    match = re.fullmatch(r"(\d{1,2})[点时](\d{1,2})?分?", raw)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return f"{hour:02d}:{minute:02d}"
        raise ParseError(f"时间超出范围：{value!r}")
    if raw.isdigit():
        if len(raw) <= 2:
            hour, minute = int(raw), 0
        elif len(raw) in (3, 4):
            hour, minute = divmod(int(raw), 100)
        else:
            raise ParseError(f"无法识别的时间：{value!r}（示例：08:00）")
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return f"{hour:02d}:{minute:02d}"
    raise ParseError(f"无法识别的时间：{value!r}（示例：08:00）")


_RANGE_SPLIT = re.compile(r"\s*(?:-|–|—|~|～|至|到)\s*")


def parse_time_range(value: Any) -> tuple[str, str]:
    """解析 ``08:00-08:45``、``8:00~8:45`` 等时间区间。"""
    raw = _text(value)
    parts = [p for p in _RANGE_SPLIT.split(raw) if p]
    if len(parts) != 2:
        raise ParseError(f"无法识别的时间区间：{value!r}（示例：08:00-08:45）")
    start, end = parse_time(parts[0]), parse_time(parts[1])
    if start >= end:
        raise ParseError(f"结束时间必须晚于开始时间：{value!r}")
    return start, end


def parse_date(value: Any) -> date:
    """解析日期，支持常见中文格式、ISO 格式和 Excel 序列号。"""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, bool) or value is None:
        raise ParseError(f"无法识别的日期：{value!r}")
    if isinstance(value, (int, float)):
        number = int(value)
        if 20000 <= number <= 80000:
            return date(1899, 12, 30) + timedelta(days=number)
        raise ParseError(f"无法识别的日期：{value!r}（示例：2027-04-15）")

    raw = _text(value)
    if not raw:
        raise ParseError("日期为空")
    # ISO 日期时间：只取日期部分
    candidate = raw.replace("/", "-")
    if "T" in candidate:
        try:
            return datetime.fromisoformat(candidate.replace("Z", "+00:00")).date()
        except ValueError:
            candidate = candidate.split("T", 1)[0]
    for pattern in ("%Y-%m-%d", "%Y.%m.%d", "%Y%m%d", "%Y年%m月%d日",
                    "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(candidate, pattern).date()
        except ValueError:
            continue
    raise ParseError(f"无法识别的日期：{value!r}（示例：2027-04-15）")


def format_date_cn(value: date) -> str:
    return f"{value.month}月{value.day}日"


def format_date_full_cn(value: date) -> str:
    return f"{value.year}年{value.month}月{value.day}日 {weekday_name(value.isoweekday())}"


def time_to_minutes(hhmm: str) -> int:
    hour, minute = parse_time(hhmm).split(":")
    return int(hour) * 60 + int(minute)


def add_minutes(hhmm: str, delta: int) -> str:
    return _time_from_minutes(time_to_minutes(hhmm) + delta)

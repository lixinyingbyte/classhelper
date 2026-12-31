"""课表导入：Excel（.xlsx，支持明细表与周课表矩阵）、JSON、ICS。

Excel 明细表表头示例（顺序不限，开始/结束时间可省略，省略时使用作息表）::

    星期 | 节次 | 课程名称 | 开始时间 | 结束时间
    周一 | 第1节 | 语文    | 08:00   | 08:45

Excel 矩阵表表头示例（至少两列是“星期一/周一/Mon”等）::

    节次 | 开始时间 | 结束时间 | 星期一 | 星期二 | …
    第1节 | 08:00   | 08:45   | 语文   | 数学   | …

JSON 支持两种形态：课程数组，或 ``{"periods": [...], "courses": [...]}``。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..models import Course, PeriodTime
from ..parsing import (
    ParseError,
    parse_period,
    parse_time,
    parse_time_range,
    parse_weekday,
    _text,
)
from .common import ImportFailure, ScheduleImportData, read_text_file
from .ics_import import load_ics_schedule

SUPPORTED_SCHEDULE_SUFFIXES = {".xlsx": "excel", ".xlsm": "excel", ".json": "json", ".ics": "ics"}
UNSUPPORTED_XLS_MESSAGE = "旧版 .xls 格式不受支持，请在 Excel/WPS 中另存为 .xlsx 后再导入。"

_WEEKDAY_HEADER_ALIASES = {"星期", "周几", "星期几", "weekday", "day"}
_HEADER_ALIASES = {
    "period": {"节次", "课节", "节", "课时", "period"},
    "name": {"课程", "课程名", "课程名称", "科目", "name", "subject", "course"},
    "start": {"开始时间", "开始", "上课时间", "start", "starttime", "开始时刻"},
    "end": {"结束时间", "结束", "下课时间", "end", "endtime", "结束时刻"},
    "range": {"时间", "上课时间", "上课时段", "时间段", "time", "timerange", "作息时间"},
}


def _norm(value: Any) -> str:
    text = _text(value).lower()
    return re.sub(r"[\s_\-]+", "", text)


def _cell_text(value: Any) -> str:
    return " ".join(_text(value).replace("\u3000", " ").split())


def _try_weekday(value: Any) -> int | None:
    try:
        return parse_weekday(value)
    except ParseError:
        return None


def _is_blank_row(row: tuple[Any, ...]) -> bool:
    return all(_cell_text(value) == "" for value in row)


def _hashable_row(row: tuple[Any, ...]) -> list[Any]:
    return list(row)


def detect_schedule_type(path: str | Path) -> str:
    suffix = Path(path).suffix.lower()
    if suffix == ".xls":
        raise ImportFailure(UNSUPPORTED_XLS_MESSAGE)
    if suffix not in SUPPORTED_SCHEDULE_SUFFIXES:
        raise ImportFailure(f"不支持的课表文件类型：{suffix or '无扩展名'}。请选择 .xlsx、.ics 或 .json 文件。")
    return SUPPORTED_SCHEDULE_SUFFIXES[suffix]


def _record_period(
    periods: dict[int, PeriodTime],
    seen_periods: set[int],
    conflicts: set[int],
    warnings: list[str],
    period: int,
    start: str,
    end: str,
) -> None:
    """记录导入文件中的作息时间。

    首次出现的节次时间覆盖旧作息表（文件里的显式时间优先）；
    同一文件后续行若时间不一致，则保留首次时间并提示冲突。
    """
    if period not in seen_periods:
        periods[period] = PeriodTime(period, start, end)
        seen_periods.add(period)
        return
    existing = periods.get(period)
    if existing is not None and (existing.start, existing.end) != (start, end) and period not in conflicts:
        conflicts.add(period)
        warnings.append(
            f"第{period}节在不同行的作息时间不一致：作息表保留 {existing.start}–{existing.end}，"
            f"相关课程仍按各自时间显示（本次为 {start}–{end}）。"
        )


# ---------------------------------------------------------------------------
# Excel 明细表
# ---------------------------------------------------------------------------

def _map_detail_header(row: tuple[Any, ...]) -> dict[str, int] | None:
    mapping: dict[str, int] = {}
    for col, raw in enumerate(row):
        key = _norm(raw)
        if not key:
            continue
        if key in _WEEKDAY_HEADER_ALIASES:
            mapping.setdefault("weekday", col)
        elif key in _HEADER_ALIASES["period"]:
            mapping.setdefault("period", col)
        elif key in _HEADER_ALIASES["name"]:
            mapping.setdefault("name", col)
        elif key in _HEADER_ALIASES["end"]:
            mapping.setdefault("end", col)
        elif key in {"开始时间", "开始", "start", "starttime", "开始时刻"}:
            mapping.setdefault("start", col)
        elif key in _HEADER_ALIASES["range"]:
            mapping.setdefault("range", col)
    if all(key in mapping for key in ("weekday", "period", "name")):
        # 有单独的结束列时，把“上课时间”视为开始列（兼容 上课时间/下课时间 表头）
        if "end" in mapping and "start" not in mapping and "range" in mapping:
            mapping["start"] = mapping.pop("range")
        return mapping
    return None


def _find_detail_header(rows: list[tuple[Any, ...]]) -> tuple[int, dict[str, int]] | None:
    for index, row in enumerate(rows[:15]):
        mapping = _map_detail_header(row)
        if mapping is not None:
            return index, mapping
    return None


def _row_value(row: list[Any], col: int | None) -> Any:
    if col is None or col < 0 or col >= len(row):
        return None
    return row[col]


def _parse_detail_excel(
    rows: list[tuple[Any, ...]],
    header_index: int,
    mapping: dict[str, int],
    base_periods: dict[int, PeriodTime],
    errors: list[str],
    warnings: list[str],
) -> tuple[list[Course], dict[int, PeriodTime]]:
    periods = dict(base_periods)
    seen_periods: set[int] = set()
    conflicts: set[int] = set()
    courses: list[Course] = []
    seen: set[tuple[int, str, str, str, str]] = set()

    for row_index in range(header_index + 1, len(rows)):
        row = _hashable_row(rows[row_index])
        if _is_blank_row(row):
            continue
        excel_row = row_index + 1
        weekday_raw = _row_value(row, mapping.get("weekday"))
        # 重复表头（多段表格）静默跳过
        if _norm(weekday_raw) in _WEEKDAY_HEADER_ALIASES:
            continue
        try:
            name_raw = _row_value(row, mapping["name"])
            name = _cell_text(name_raw)
            if not name:
                raise ValueError("课程名称为空")
            weekday = parse_weekday(weekday_raw)
            period = parse_period(_row_value(row, mapping["period"]))

            start: str | None = None
            end: str | None = None
            start_col, end_col, range_col = mapping.get("start"), mapping.get("end"), mapping.get("range")
            if start_col is not None and end_col is not None:
                start_raw, end_raw = _row_value(row, start_col), _row_value(row, end_col)
                if _cell_text(start_raw) == "" and _cell_text(end_raw) == "":
                    pass  # 整段留空：稍后用作息表补齐
                elif _cell_text(end_raw) == "":
                    # 结束列为空时，允许开始列里写的是“08:00-08:45”区间
                    try:
                        start, end = parse_time_range(start_raw)
                    except ParseError:
                        start = parse_time(start_raw)
                else:
                    start, end = parse_time(start_raw), parse_time(end_raw)
            elif range_col is not None:
                start, end = parse_time_range(_row_value(row, range_col))
            elif start_col is not None:
                # 只有一列时间：既可能是区间，也可能是开始时间
                raw_value = _row_value(row, start_col)
                try:
                    start, end = parse_time_range(raw_value)
                except ParseError:
                    start = parse_time(raw_value)

            if start is None or end is None:
                base = periods.get(period)
                if base is None:
                    raise ValueError(f"缺少开始/结束时间，且作息表中没有第{period}节")
                start, end = base.start, base.end

            course = Course(weekday, period, name, start, end)
        except Exception as exc:  # noqa: BLE001 - 逐行记录，继续解析其他行
            errors.append(f"第 {excel_row} 行：{exc}")
            continue

        key = (course.weekday, course.start, course.end, course.period, course.name)
        if key in seen:
            warnings.append(f"第 {excel_row} 行：课程“{course.name}”与前面的记录重复，已跳过")
            continue
        seen.add(key)
        _record_period(periods, seen_periods, conflicts, warnings, course.period, course.start, course.end)
        courses.append(course)

    return courses, periods


# ---------------------------------------------------------------------------
# Excel 周课表矩阵
# ---------------------------------------------------------------------------

def _find_matrix_header(rows: list[tuple[Any, ...]]) -> tuple[int, dict[int, int]] | None:
    for index, row in enumerate(rows[:15]):
        mapping: dict[int, int] = {}
        for col, value in enumerate(row):
            weekday = _try_weekday(value)
            if weekday is not None:
                mapping[col] = weekday
        # 至少两个星期列，避免把普通明细数据误判为矩阵
        if len(mapping) >= 2 and len(set(mapping.values())) >= 2:
            return index, mapping
    return None


def _matrix_columns(header: tuple[Any, ...], weekday_cols: dict[int, int]) -> dict[str, int | None]:
    columns: dict[str, int | None] = {"period": None, "start": None, "end": None, "range": None}
    for col, raw in enumerate(header):
        if col in weekday_cols:
            continue
        key = _norm(raw)
        if not key:
            continue
        if key in _HEADER_ALIASES["period"]:
            columns["period"] = columns["period"] if columns["period"] is not None else col
        elif key in {"开始时间", "开始", "start", "starttime"}:
            columns["start"] = columns["start"] if columns["start"] is not None else col
        elif key in {"结束时间", "结束", "end", "endtime"}:
            columns["end"] = columns["end"] if columns["end"] is not None else col
        elif key in _HEADER_ALIASES["range"]:
            columns["range"] = columns["range"] if columns["range"] is not None else col
    if columns["period"] is None:
        # 默认第一列是节次
        columns["period"] = 0 if 0 not in weekday_cols else None
    return columns


def _try_range(value: Any) -> tuple[str, str] | None:
    try:
        return parse_time_range(value)
    except ParseError:
        return None


def _parse_matrix_excel(
    rows: list[tuple[Any, ...]],
    header_index: int,
    weekday_cols: dict[int, int],
    base_periods: dict[int, PeriodTime],
    errors: list[str],
    warnings: list[str],
) -> tuple[list[Course], dict[int, PeriodTime]]:
    periods = dict(base_periods)
    seen_periods: set[int] = set()
    conflicts: set[int] = set()
    courses: list[Course] = []
    seen: set[tuple[int, str, str, str, str]] = set()
    columns = _matrix_columns(rows[header_index], weekday_cols)

    for row_index in range(header_index + 1, len(rows)):
        row = _hashable_row(rows[row_index])
        if _is_blank_row(row):
            continue
        excel_row = row_index + 1
        entries: list[tuple[int, str]] = []
        for col, weekday in weekday_cols.items():
            value = _cell_text(_row_value(row, col))
            if value in ("", "-", "—", "/", "无"):
                continue
            entries.append((weekday, value))
        if not entries:
            continue

        # 解析节次
        period: int | None = None
        period_raw = _row_value(row, columns["period"])
        try:
            period = parse_period(period_raw)
        except ParseError:
            for col, value in enumerate(row):
                if col in weekday_cols:
                    continue
                try:
                    period = parse_period(value)
                    break
                except ParseError:
                    continue
        if period is None:
            errors.append(f"第 {excel_row} 行：无法识别节次（{period_raw!r}），该行课程已跳过")
            continue

        # 解析时间：优先开始/结束列，其次区间列，最后在本行非星期列里寻找“HH:MM-HH:MM”
        start: str | None = None
        end: str | None = None
        try:
            if columns["start"] is not None and columns["end"] is not None:
                start_raw, end_raw = _row_value(row, columns["start"]), _row_value(row, columns["end"])
                if _cell_text(start_raw) or _cell_text(end_raw):
                    start, end = parse_time(start_raw), parse_time(end_raw)
            elif columns["range"] is not None:
                start, end = parse_time_range(_row_value(row, columns["range"]))
            else:
                for col, value in enumerate(row):
                    if col in weekday_cols:
                        continue
                    parsed = _try_range(value)
                    if parsed is not None:
                        start, end = parsed
                        break
        except ParseError as exc:
            errors.append(f"第 {excel_row} 行：{exc}")
            continue

        if start is None or end is None:
            base = periods.get(period)
            if base is None:
                errors.append(f"第 {excel_row} 行：缺少开始/结束时间，且作息表中没有第{period}节，该行课程已跳过")
                continue
            start, end = base.start, base.end

        _record_period(periods, seen_periods, conflicts, warnings, period, start, end)
        for weekday, name in entries:
            try:
                course = Course(weekday, period, name, start, end)
            except ValueError as exc:
                errors.append(f"第 {excel_row} 行：{exc}")
                continue
            key = (course.weekday, course.start, course.end, course.period, course.name)
            if key in seen:
                warnings.append(f"第 {excel_row} 行：课程“{course.name}”与前面的记录重复，已跳过")
                continue
            seen.add(key)
            courses.append(course)

    return courses, periods


# ---------------------------------------------------------------------------
# JSON 课表
# ---------------------------------------------------------------------------

def _first_present(mapping: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def _normalize_json_periods(
    raw: Any, base: dict[int, PeriodTime], warnings: list[str]
) -> tuple[dict[int, PeriodTime], set[int]]:
    periods = dict(base)
    declared: set[int] = set()
    if raw is None:
        return periods, declared
    if not isinstance(raw, list):
        warnings.append("JSON 中的 periods 不是数组，已忽略")
        return periods, declared
    for index, item in enumerate(raw, 1):
        try:
            if not isinstance(item, dict):
                raise ValueError("条目不是对象")
            period = PeriodTime.from_dict(item)
            periods[period.period] = period
            declared.add(period.period)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"JSON periods 第 {index} 项无效：{exc}")
    return periods, declared


def load_json_schedule(
    text: str,
    source_path: str = "",
    existing_periods: dict[int, PeriodTime] | None = None,
) -> ScheduleImportData:
    base = dict(existing_periods or {})
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ImportFailure(f"JSON 课表格式错误：第 {exc.lineno} 行第 {exc.colno} 列，{exc.msg}") from exc

    warnings: list[str] = []
    errors: list[str] = []
    if isinstance(data, dict):
        periods, declared_periods = _normalize_json_periods(data.get("periods"), base, warnings)
        items = data.get("courses")
    elif isinstance(data, list):
        periods, declared_periods = dict(base), set()
        items = data
    else:
        raise ImportFailure("JSON 课表根节点应为课程数组，或包含 courses 数组的对象。")

    if not isinstance(items, list):
        raise ImportFailure("JSON 课表中缺少 courses 数组。")

    conflicts: set[int] = set()
    explicit_seen: set[int] = set()
    courses: list[Course] = []
    seen: set[tuple[int, str, str, str, str]] = set()
    for index, item in enumerate(items, 1):
        try:
            if not isinstance(item, dict):
                raise ValueError("课程条目应为对象")
            weekday = _first_present(item, ("weekday", "星期", "周几", "day"))
            period_raw = _first_present(item, ("period", "节次", "节"))
            name = _first_present(item, ("name", "课程", "课程名", "课程名称", "course"))
            raw_start = _first_present(item, ("start", "开始时间", "开始"))
            raw_end = _first_present(item, ("end", "结束时间", "结束"))
            if name is None or _cell_text(name) == "":
                raise ValueError("课程名称为空")
            period_no = parse_period(period_raw)
            explicit = raw_start is not None or raw_end is not None
            if not explicit:
                base_period = periods.get(period_no)
                if base_period is None:
                    raise ValueError(f"缺少开始/结束时间，且作息表中没有第{period_no}节")
                start, end = base_period.start, base_period.end
            else:
                start, end = parse_time(raw_start), parse_time(raw_end)
            course = Course(weekday, period_no, _cell_text(name), start, end)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"第 {index} 条课程：{exc}")
            continue
        key = (course.weekday, course.start, course.end, course.period, course.name)
        if key in seen:
            warnings.append(f"第 {index} 条课程“{course.name}”重复，已跳过")
            continue
        seen.add(key)
        # 顶层 periods 优先；否则文件中首次出现的显式课程时间会覆盖旧作息表
        if explicit and course.period not in declared_periods:
            if course.period not in explicit_seen:
                periods[course.period] = PeriodTime(course.period, course.start, course.end)
                explicit_seen.add(course.period)
            else:
                kept = periods.get(course.period)
                if kept and (kept.start, kept.end) != (course.start, course.end) and course.period not in conflicts:
                    conflicts.add(course.period)
                    warnings.append(
                        f"第{course.period}节在 JSON 中的时间不一致：作息表保留 {kept.start}–{kept.end}，"
                        f"课程“{course.name}”仍按 {course.start}–{course.end} 显示。"
                    )
        elif course.period not in periods:
            periods[course.period] = PeriodTime(course.period, course.start, course.end)
        courses.append(course)

    if not courses:
        raise ImportFailure("JSON 课表中没有有效课程。", errors)
    courses.sort(key=lambda c: (c.weekday, c.start, c.period, c.name))
    return ScheduleImportData(
        courses=courses,
        periods=periods,
        errors=errors,
        warnings=warnings,
        source_path=source_path,
        source_type="json",
    )


# ---------------------------------------------------------------------------
# Excel 入口与统一调度
# ---------------------------------------------------------------------------

def _load_excel_schedule(
    path: Path,
    base_periods: dict[int, PeriodTime],
) -> ScheduleImportData:
    try:
        from openpyxl import load_workbook
        from openpyxl.utils.exceptions import InvalidFileException
    except ImportError as exc:  # pragma: no cover - 依赖缺失时给出可操作提示
        raise ImportFailure("缺少 openpyxl，无法导入 Excel 课表。请先执行：pip install openpyxl") from exc

    try:
        workbook = load_workbook(filename=str(path), read_only=True, data_only=True)
    except FileNotFoundError as exc:
        raise ImportFailure(f"文件不存在：{path}") from exc
    except PermissionError as exc:
        raise ImportFailure(f"无法打开 Excel 文件（权限不足或被 Excel/WPS 占用）：{path}") from exc
    except (InvalidFileException, OSError, ValueError) as exc:
        # .xlsx 实际是坏文件或旧格式伪装
        raise ImportFailure(f"无法打开 Excel 课表：{path}（{exc}）") from exc

    best_errors: list[str] = []
    recognized = False
    try:
        for worksheet in workbook.worksheets:
            try:
                rows = list(worksheet.iter_rows(values_only=True))
            except Exception as exc:  # noqa: BLE001
                best_errors.append(f"工作表“{worksheet.title}”读取失败：{exc}")
                continue
            if len(rows) > 5000:
                rows = rows[:5000]
            rows = [tuple(row) if isinstance(row, (list, tuple)) else (row,) for row in rows]
            sheet_errors: list[str] = []
            sheet_warnings: list[str] = []

            detail_header = _find_detail_header(rows)
            if detail_header is not None:
                recognized = True
                header_index, mapping = detail_header
                courses, periods = _parse_detail_excel(
                    rows, header_index, mapping, base_periods, sheet_errors, sheet_warnings
                )
                if courses:
                    return ScheduleImportData(
                        courses=sorted(courses, key=lambda c: (c.weekday, c.start, c.period, c.name)),
                        periods=periods,
                        errors=sheet_errors,
                        warnings=sheet_warnings,
                        source_path=str(path),
                        source_type="excel",
                        sheet_name=worksheet.title,
                    )
                best_errors.extend(f"工作表“{worksheet.title}”：{item}" for item in sheet_errors)
                continue

            matrix_header = _find_matrix_header(rows)
            if matrix_header is not None:
                recognized = True
                header_index, weekday_cols = matrix_header
                courses, periods = _parse_matrix_excel(
                    rows, header_index, weekday_cols, base_periods, sheet_errors, sheet_warnings
                )
                if courses:
                    return ScheduleImportData(
                        courses=sorted(courses, key=lambda c: (c.weekday, c.start, c.period, c.name)),
                        periods=periods,
                        errors=sheet_errors,
                        warnings=sheet_warnings,
                        source_path=str(path),
                        source_type="excel",
                        sheet_name=worksheet.title,
                    )
                best_errors.extend(f"工作表“{worksheet.title}”：{item}" for item in sheet_errors)
                continue
    finally:
        try:
            workbook.close()
        except Exception:  # noqa: BLE001
            pass

    if recognized:
        raise ImportFailure(
            "Excel 文件中没有读取到有效课程。请检查单元格内容及行列格式。",
            best_errors[:30],
        )
    raise ImportFailure(
        "无法识别 Excel 课表格式。\n"
        "请使用以下任一表头：\n"
        "1）明细表：星期 | 节次 | 课程名称 | 开始时间 | 结束时间\n"
        "2）矩阵表：节次 | 开始时间 | 结束时间 | 星期一 | 星期二 | …",
        best_errors[:30],
    )


def load_schedule_file(
    path: str | Path,
    existing_periods: list[PeriodTime] | None = None,
    kind: str | None = None,
) -> ScheduleImportData:
    """读取课表文件并统一转换为 ``ScheduleImportData``。

    ``existing_periods`` 用于补齐缺少时间列的课程并为 ICS 匹配节次；
    返回的 ``periods`` 是合并后的完整作息表。
    """
    target = Path(path)
    source_type = (kind or detect_schedule_type(target)).lower()
    if source_type == "xlsx":
        source_type = "excel"
    base = {p.period: p for p in (existing_periods or [])}

    if source_type == "excel":
        data = _load_excel_schedule(target, base)
    elif source_type == "json":
        data = load_json_schedule(read_text_file(target), str(target), base)
    elif source_type == "ics":
        data = load_ics_schedule(read_text_file(target), str(target), base)
    else:
        raise ImportFailure(f"不支持的课表格式：{source_type}")

    if not data.courses:
        raise ImportFailure("课表中没有有效课程。", data.errors[:30])
    return data


__all__ = [
    "SUPPORTED_SCHEDULE_SUFFIXES",
    "detect_schedule_type",
    "load_json_schedule",
    "load_schedule_file",
]

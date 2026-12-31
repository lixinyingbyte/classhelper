"""普通考试导入：CSV、JSON、Excel（.xlsx）。

统一格式：
- CSV：第一行表头 ``name,date``，例如 ``期中考试,2027-04-15``；
- JSON：``[{"name": "期中考试", "date": "2027-04-15"}]``（也支持 ``{"exams": [...]}``）；
- Excel：第一行表头包含 name、date，第二行起为数据（日期单元格可为日期或文本）。
"""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Any

from ..models import Exam
from ..parsing import _text, parse_date
from .common import ExamImportData, ImportFailure, read_text_file

SUPPORTED_EXAM_SUFFIXES = {".csv": "csv", ".json": "json", ".xlsx": "excel", ".xlsm": "excel"}
NAME_KEYS = {"name", "考试名称", "名称", "考试", "exam", "examname"}
DATE_KEYS = {"date", "考试日期", "日期", "时间", "examdate"}
_NAME_FIELD_ALIASES = ("name", "考试名称", "名称", "考试", "examname", "exam")
_DATE_FIELD_ALIASES = ("date", "考试日期", "日期", "时间", "examdate")


def _norm(value: Any) -> str:
    return re.sub(r"[\s_\-]+", "", _text(value).lower())


def _cell_text(value: Any) -> str:
    return " ".join(_text(value).replace("\u3000", " ").split())


def detect_exam_type(path: str | Path) -> str:
    suffix = Path(path).suffix.lower()
    if suffix == ".xls":
        raise ImportFailure("旧版 .xls 格式不受支持，请在 Excel/WPS 中另存为 .xlsx 后再导入。")
    if suffix not in SUPPORTED_EXAM_SUFFIXES:
        raise ImportFailure(f"不支持的考试文件类型：{suffix or '无扩展名'}。请选择 .csv、.json 或 .xlsx 文件。")
    return SUPPORTED_EXAM_SUFFIXES[suffix]


def _finalize(exams: list[Exam], errors: list[str], warnings: list[str], path: Path) -> ExamImportData:
    if not exams:
        raise ImportFailure("未读取到有效的考试记录，请检查文件内容。", errors[:30])
    by_key: dict[tuple[Any, str], Exam] = {}
    for exam in exams:
        key = (exam.date, exam.name)
        if key in by_key:
            warnings.append(f"考试“{exam.name}”（{exam.date.isoformat()}）重复出现，已合并为一条。")
        by_key[key] = exam
    ordered = sorted(by_key.values(), key=lambda e: (e.date, e.name))
    return ExamImportData(ordered, errors, warnings, str(path))


def _parse_csv(path: Path) -> ExamImportData:
    text = read_text_file(path)
    if not text.strip():
        raise ImportFailure(f"CSV 文件为空：{path}")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    errors: list[str] = []
    warnings: list[str] = []
    exams: list[Exam] = []

    try:
        rows = list(reader)
    except csv.Error as exc:
        raise ImportFailure(f"CSV 文件解析失败：{exc}") from exc

    header_index: int | None = None
    name_col: int | None = None
    date_col: int | None = None
    for index, row in enumerate(rows[:10]):
        if all(_cell_text(cell) == "" for cell in row):
            continue
        mapped: dict[str, int] = {}
        for col, cell in enumerate(row):
            key = _norm(cell)
            if key in NAME_KEYS:
                mapped.setdefault("name", col)
            elif key in DATE_KEYS:
                mapped.setdefault("date", col)
        if "name" in mapped and "date" in mapped:
            header_index, name_col, date_col = index, mapped["name"], mapped["date"]
            break
        break  # 只把第一行非空内容当作表头
    if header_index is None or name_col is None or date_col is None:
        first = next((row for row in rows if any(_cell_text(c) for c in row)), [])
        raise ImportFailure(
            "CSV 表头无法识别。第一行应包含 name 和 date 两列，例如：name,date\n"
            f"实际第一行：{','.join(_cell_text(c) for c in first) or '（空）'}"
        )

    for index in range(header_index + 1, len(rows)):
        row = rows[index]
        if all(_cell_text(cell) == "" for cell in row):
            continue
        line_no = index + 1
        name_raw = _cell_text(row[name_col]) if name_col < len(row) else ""
        date_raw = row[date_col] if date_col < len(row) else ""
        if not name_raw:
            errors.append(f"第 {line_no} 行：考试名称为空")
            continue
        try:
            exams.append(Exam(name_raw, parse_date(date_raw)))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"第 {line_no} 行：{exc}")
    return _finalize(exams, errors, warnings, path)


def _load_json_exam_items(data: Any) -> list[Any]:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("exams", "考试", "考试列表"):
            if key in data:
                value = data[key]
                if isinstance(value, list):
                    return value
                raise ImportFailure(f"JSON 中的 {key} 字段应为数组。")
        raise ImportFailure("JSON 对象中缺少 exams 数组。")
    raise ImportFailure("JSON 考试文件根节点应为数组，或包含 exams 数组的对象。")


def _parse_json(path: Path) -> ExamImportData:
    try:
        data = json.loads(read_text_file(path))
    except json.JSONDecodeError as exc:
        raise ImportFailure(f"JSON 格式错误：第 {exc.lineno} 行第 {exc.colno} 列，{exc.msg}") from exc
    items = _load_json_exam_items(data)
    errors: list[str] = []
    warnings: list[str] = []
    exams: list[Exam] = []
    for index, item in enumerate(items, 1):
        if not isinstance(item, dict):
            errors.append(f"第 {index} 条：应为包含 name 和 date 的对象")
            continue
        name = next((item[k] for k in _NAME_FIELD_ALIASES if k in item and item[k] is not None), None)
        date_value = next((item[k] for k in _DATE_FIELD_ALIASES if k in item and item[k] is not None), None)
        if name is None or _cell_text(name) == "":
            errors.append(f"第 {index} 条：缺少考试名称 name")
            continue
        if date_value is None or _cell_text(date_value) == "":
            errors.append(f"第 {index} 条：缺少考试日期 date")
            continue
        try:
            exams.append(Exam(_cell_text(name), parse_date(date_value)))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"第 {index} 条：{exc}")
    return _finalize(exams, errors, warnings, path)


def _parse_excel(path: Path) -> ExamImportData:
    try:
        from openpyxl import load_workbook
        from openpyxl.utils.exceptions import InvalidFileException
    except ImportError as exc:  # pragma: no cover
        raise ImportFailure("缺少 openpyxl，无法导入 Excel 考试文件。请先执行：pip install openpyxl") from exc

    try:
        workbook = load_workbook(filename=str(path), read_only=True, data_only=True)
    except FileNotFoundError as exc:
        raise ImportFailure(f"文件不存在：{path}") from exc
    except PermissionError as exc:
        raise ImportFailure(f"无法打开 Excel 文件（权限不足或被 Excel/WPS 占用）：{path}") from exc
    except (InvalidFileException, OSError, ValueError) as exc:
        raise ImportFailure(f"无法打开 Excel 考试文件：{path}（{exc}）") from exc

    errors: list[str] = []
    warnings: list[str] = []
    exams: list[Exam] = []
    recognized = False
    try:
        for worksheet in workbook.worksheets:
            try:
                rows = list(worksheet.iter_rows(values_only=True))
            except Exception as exc:  # noqa: BLE001
                errors.append(f"工作表“{worksheet.title}”读取失败：{exc}")
                continue
            header_index: int | None = None
            name_col = date_col = None
            for index, row in enumerate(rows[:10]):
                mapped: dict[str, int] = {}
                for col, cell in enumerate(row):
                    key = _norm(cell)
                    if key in NAME_KEYS:
                        mapped.setdefault("name", col)
                    elif key in DATE_KEYS:
                        mapped.setdefault("date", col)
                if "name" in mapped and "date" in mapped:
                    header_index, name_col, date_col = index, mapped["name"], mapped["date"]
                    break
            if header_index is None or name_col is None or date_col is None:
                continue
            recognized = True
            for row_index in range(header_index + 1, len(rows)):
                row = rows[row_index]
                if all(_cell_text(cell) == "" for cell in row):
                    continue
                line_no = row_index + 1
                name_raw = _cell_text(row[name_col]) if name_col < len(row) else ""
                date_raw = row[date_col] if date_col < len(row) else ""
                if not name_raw:
                    errors.append(f"工作表“{worksheet.title}”第 {line_no} 行：考试名称为空")
                    continue
                try:
                    exams.append(Exam(name_raw, parse_date(date_raw)))
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"工作表“{worksheet.title}”第 {line_no} 行：{exc}")
            if exams:
                break
    finally:
        try:
            workbook.close()
        except Exception:  # noqa: BLE001
            pass

    if not recognized:
        raise ImportFailure(
            "无法识别 Excel 考试表格式。第一行表头应包含 name 和 date 两列，第二行起为考试数据。",
            errors[:30],
        )
    return _finalize(exams, errors, warnings, path)


def load_exam_file(path: str | Path, kind: str | None = None) -> ExamImportData:
    """读取考试文件并返回解析结果；是否过滤过期考试由调用方处理。"""
    target = Path(path)
    source_type = (kind or detect_exam_type(target)).lower()
    if source_type == "xlsx":
        source_type = "excel"
    if source_type == "csv":
        return _parse_csv(target)
    if source_type == "json":
        return _parse_json(target)
    if source_type == "excel":
        return _parse_excel(target)
    raise ImportFailure(f"不支持的考试文件格式：{source_type}")


__all__ = ["SUPPORTED_EXAM_SUFFIXES", "detect_exam_type", "load_exam_file"]

"""阶段二导入器测试：Excel/JSON/ICS 课表与 CSV/JSON/Excel 考试。"""

from __future__ import annotations

import json
from datetime import date, datetime

import pytest
from openpyxl import Workbook

from app.countdowns import exam_import_summary
from app.importers.common import ImportFailure
from app.importers.exam_import import load_exam_file
from app.importers.schedule_import import load_schedule_file
from app.models import PeriodTime


BASE_PERIODS = [
    PeriodTime(1, "08:00", "08:45"),
    PeriodTime(2, "08:55", "09:40"),
    PeriodTime(3, "10:10", "10:55"),
]


def _write_xlsx(path, rows, title="课表"):
    wb = Workbook()
    ws = wb.active
    ws.title = title
    for row in rows:
        ws.append(row)
    wb.save(path)
    wb.close()
    return path


# ---------------------------------------------------------------------------
# Excel 课表
# ---------------------------------------------------------------------------

def test_excel_detail_with_title_and_errors(tmp_path):
    path = _write_xlsx(tmp_path / "detail.xlsx", [
        ["2027 年春季学期课程表"],  # 标题行
        ["星期", "节次", "课程名称", "开始时间", "结束时间"],
        ["周一", "第1节", "语文", "08:00", "08:45"],
        ["周一", "第2节", "数学", "09:00", "09:45"],       # 覆盖默认第2节时间
        ["周八", "第3节", "坏星期", "10:10", "10:55"],     # 第 5 行错误
        ["周三", "第3节", "英语", "10:10", "10:55"],
        ["周四", "第4节", "缺时间", "", ""],               # 作息表无第4节 -> 第 7 行错误
        ["周一", "第1节", "语文", "08:00", "08:45"],       # 重复
    ])
    data = load_schedule_file(path, BASE_PERIODS)
    assert data.source_type == "excel" and data.sheet_name == "课表"
    assert [(c.weekday, c.period, c.name) for c in data.courses] == [
        (1, 1, "语文"), (1, 2, "数学"), (3, 3, "英语"),
    ]
    # 文件中的显式时间覆盖旧作息表
    assert data.periods[2] == PeriodTime(2, "09:00", "09:45")
    assert data.periods[1] == PeriodTime(1, "08:00", "08:45")
    assert data.periods[3] == PeriodTime(3, "10:10", "10:55")
    assert len(data.errors) == 2
    assert "第 5 行" in data.errors[0] and "星期" in data.errors[0]
    assert "第 7 行" in data.errors[1] and "第4节" in data.errors[1]
    assert any("重复" in w for w in data.warnings)


def test_excel_detail_uses_base_periods_when_times_omitted(tmp_path):
    path = _write_xlsx(tmp_path / "no_time.xlsx", [
        ["星期", "节次", "课程"],
        ["周二", "第2节", "物理"],
        ["周五", "第1节", "化学"],
    ])
    data = load_schedule_file(path, BASE_PERIODS)
    assert [(c.name, c.start, c.end) for c in data.courses] == [
        ("物理", "08:55", "09:40"), ("化学", "08:00", "08:45"),
    ]
    assert data.errors == []


def test_excel_detail_support_chinese_headers_and_time_range(tmp_path):
    path = _write_xlsx(tmp_path / "cn.xlsx", [
        ["周几", "节次", "科目", "上课时间", "下课时间"],
        ["星期四", "第1节", "历史", "07:50", "08:35"],
        ["星期五", "第2节", "地理", "09:00", "09:45"],
    ])
    data = load_schedule_file(path, BASE_PERIODS)
    assert [(c.weekday, c.name, c.start, c.end) for c in data.courses] == [
        (4, "历史", "07:50", "08:35"), (5, "地理", "09:00", "09:45"),
    ]
    assert data.periods[1] == PeriodTime(1, "07:50", "08:35")


def test_excel_matrix(tmp_path):
    path = _write_xlsx(tmp_path / "matrix.xlsx", [
        ["节次", "开始时间", "结束时间", "星期一", "星期二", "星期三", "星期四", "星期五"],
        ["第1节", "08:00", "08:45", "语文", "", "英语", "", "物理"],
        ["第2节", "08:55", "09:40", "数学", "生物", "-", "", "化学"],
        ["第3节", "", "", "", "音乐", "", "", ""],  # 缺时间且第3节无默认时间 -> 报错；但第3节在 BASE 中不存在
    ])
    data = load_schedule_file(path, BASE_PERIODS[:2])
    names = {(c.weekday, c.period, c.name) for c in data.courses}
    assert (1, 1, "语文") in names and (5, 2, "化学") in names and (2, 3, "音乐") not in names
    assert len(data.courses) == 6
    assert any("第 4 行" in e and "第3节" in e for e in data.errors)
    assert data.periods[1] == PeriodTime(1, "08:00", "08:45")


def test_excel_matrix_without_time_columns_uses_base_periods(tmp_path):
    path = _write_xlsx(tmp_path / "matrix2.xlsx", [
        ["节次", "周一", "周二"],
        ["第一节", "语文", "数学"],
        ["第二节", "英语", ""],
    ])
    data = load_schedule_file(path, BASE_PERIODS)
    by_name = {c.name: c for c in data.courses}
    assert len(data.courses) == 3
    assert (by_name["语文"].start, by_name["语文"].end) == ("08:00", "08:45")
    assert (by_name["英语"].start, by_name["英语"].end) == ("08:55", "09:40")


def test_excel_unrecognized_format_raises():
    path = _write_xlsx_unrecognized()
    with pytest.raises(ImportFailure) as info:
        load_schedule_file(path, BASE_PERIODS)
    message = info.value.full_message()
    assert "无法识别 Excel 课表格式" in message
    assert "明细表" in message and "矩阵表" in message


def _write_xlsx_unrecognized():
    import tempfile
    from pathlib import Path

    folder = Path(tempfile.mkdtemp(prefix="schedule_bad_"))
    path = folder / "bad.xlsx"
    _write_xlsx(path, [["随便", "写点", "什么"], ["没有", "课表", "结构"]])
    return path


def test_excel_recognized_but_empty_reports_rows(tmp_path):
    path = _write_xlsx(tmp_path / "empty.xlsx", [
        ["星期", "节次", "课程名称"],
        ["周八", "第1节", "错误"],
    ])
    with pytest.raises(ImportFailure) as info:
        load_schedule_file(path, BASE_PERIODS)
    assert "没有读取到有效课程" in info.value.message
    assert any("第 2 行" in d for d in info.value.details)


def test_xls_and_unknown_suffix_rejected(tmp_path):
    for name in ("old.xls", "notes.txt"):
        path = tmp_path / name
        path.write_text("x", encoding="utf-8")
        with pytest.raises(ImportFailure):
            load_schedule_file(path, BASE_PERIODS)


# ---------------------------------------------------------------------------
# JSON 课表
# ---------------------------------------------------------------------------

def test_json_schedule_object_form(tmp_path):
    path = tmp_path / "schedule.json"
    path.write_text(json.dumps({
        "periods": [{"period": 1, "start": "08:05", "end": "08:50"}],
        "courses": [
            {"weekday": 1, "period": 1, "name": "语文", "start": "08:05", "end": "08:50"},
            {"星期": "周二", "节次": "第2节", "课程": "数学"},  # 时间从 periods/旧作息表补齐
            {"weekday": 9, "period": 1, "name": "坏课", "start": "08:00", "end": "08:45"},
            "oops",
        ],
    }, ensure_ascii=False), encoding="utf-8")
    data = load_schedule_file(path, BASE_PERIODS)
    assert [(c.weekday, c.period, c.name) for c in data.courses] == [(1, 1, "语文"), (2, 2, "数学")]
    assert data.courses[0].start == "08:05" and data.periods[1].start == "08:05"
    assert data.courses[1].start == "08:55" and data.periods[2].start == "08:55"
    assert len(data.errors) == 2
    assert "第 3 条" in data.errors[0] and "第 4 条" in data.errors[1]


def test_json_schedule_list_form_overrides_period_time(tmp_path):
    path = tmp_path / "list.json"
    path.write_text(json.dumps([
        {"weekday": "Mon", "period": 1, "name": "语文", "start": "07:45", "end": "08:30"},
        {"weekday": "Mon", "period": 1, "name": "数学", "start": "07:50", "end": "08:35"},
    ], ensure_ascii=False), encoding="utf-8")
    data = load_schedule_file(path, BASE_PERIODS)
    assert len(data.courses) == 2
    assert data.periods[1] == PeriodTime(1, "07:45", "08:30")
    assert any("时间不一致" in w for w in data.warnings)


def test_json_invalid_syntax_reports_line(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text('[{"weekday": 1,,}]', encoding="utf-8")
    with pytest.raises(ImportFailure) as info:
        load_schedule_file(path, BASE_PERIODS)
    assert "第 1 行" in info.value.message and "JSON" in info.value.message


def test_json_empty_or_wrong_root(tmp_path):
    for content in ('{"foo": 1}', "[]", '"hello"'):
        path = tmp_path / "empty.json"
        path.write_text(content, encoding="utf-8")
        with pytest.raises(ImportFailure):
            load_schedule_file(path, BASE_PERIODS)


# ---------------------------------------------------------------------------
# ICS 课表
# ---------------------------------------------------------------------------

ICS_SAMPLE = r"""BEGIN:VCALENDAR
VERSION:2.0
X-WR-TIMEZONE:Asia/Shanghai
BEGIN:VEVENT
UID:1
SUMMARY:语文
DTSTART;TZID=Asia/Shanghai:20260907T080000
DTEND;TZID=Asia/Shanghai:20260907T084500
RRULE:FREQ=WEEKLY;BYDAY=MO,WE,FR
END:VEVENT
BEGIN:VEVENT
UID:2
SUMMARY:数学\, 提高班
DTSTART;TZID=Asia/Shanghai:20260908T085500
DTEND;TZID=Asia/Shanghai:20260908T094000
RRULE:FREQ=WEEKLY;BYDAY=TU
END:VEVENT
BEGIN:VEVENT
UID:3
SUMMARY:信息学
DTSTART;TZID=Asia/Shanghai:20260907T191000
DTEND;TZID=Asia/Shanghai:20260907T195000
RRULE:FREQ=WEEKLY;BYDAY=MO
END:VEVENT
BEGIN:VEVENT
UID:4
SUMMARY:单次讲座
DTSTART;TZID=Asia/Shanghai:20260910T140000
DTEND;TZID=Asia/Shanghai:20260910T144500
END:VEVENT
BEGIN:VEVENT
UID:5
SUMMARY:坏规则
DTSTART;TZID=Asia/Shanghai:20260910T140000
DTEND;TZID=Asia/Shanghai:20260910T144500
RRULE:FREQ=DAILY
END:VEVENT
BEGIN:VEVENT
UID:6
SUMMARY:全天活动
DTSTART;VALUE=DATE:20260910
DTEND;VALUE=DATE:20260911
END:VEVENT
END:VCALENDAR
"""


def test_ics_weekly_and_period_assignment():
    data = load_schedule_file_text(ICS_SAMPLE, "ics")
    courses = {(c.weekday, c.period, c.name) for c in data.courses}
    assert (1, 1, "语文") in courses        # 匹配旧作息表第 1 节
    assert (3, 1, "语文") in courses and (5, 1, "语文") in courses
    assert (2, 2, "数学, 提高班") in courses
    # 未匹配旧作息表的两个时间按时钟顺序分配第 4、5 节：14:00 -> 第4节，19:10 -> 第5节
    assert (4, 4, "单次讲座") in courses
    assert (1, 5, "信息学") in courses
    assert data.periods[4] == PeriodTime(4, "14:00", "14:45")
    assert data.periods[5] == PeriodTime(5, "19:10", "19:50")
    assert any("不是每周重复" in w for w in data.warnings)
    assert any("自动分配新节次" in w for w in data.warnings)
    assert any("FREQ=WEEKLY" in e and "坏规则" in e for e in data.errors)
    assert any("全天" in e and "全天活动" in e for e in data.errors)
    assert len(data.courses) == 6


def load_schedule_file_text(text, kind):
    import tempfile
    from pathlib import Path

    path = Path(tempfile.mkdtemp(prefix="ics_test_")) / "schedule.ics"
    path.write_bytes(text.encode("utf-8"))  # 保留原始 CRLF，避免 Windows 文本模式重复转换
    return load_schedule_file(path, BASE_PERIODS, kind)


def test_ics_without_base_periods_assigns_sequential_periods(tmp_path):
    path = tmp_path / "plain.ics"
    path.write_text(ICS_SAMPLE, encoding="utf-8")
    data = load_schedule_file(path, [])
    # 按时间顺序：08:00 第 1 节，08:55 第 2 节，14:00 第 3 节，19:10 第 4 节
    by_name = {c.name: c.period for c in data.courses}
    assert by_name["语文"] == 1 and by_name["数学, 提高班"] == 2
    assert by_name["单次讲座"] == 3 and by_name["信息学"] == 4


def test_ics_line_folding_and_missing_end():
    text = "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nSUMMARY:高等\r\n 数学\r\nDTSTART:20260907T080000\r\nDTEND:20260907T084500\r\nRRULE:FREQ=WEEKLY;BYDAY=MO\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\nSUMMARY:没有结束\r\nDTSTART:20260907T100000\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    data = load_schedule_file_text(text, "ics")
    assert [c.name for c in data.courses] == ["高等数学"]
    assert any("缺少 DTEND" in e for e in data.errors)


def test_ics_no_events_or_no_valid_courses(tmp_path):
    path = tmp_path / "empty.ics"
    path.write_text("BEGIN:VCALENDAR\nEND:VCALENDAR\n", encoding="utf-8")
    with pytest.raises(ImportFailure) as info:
        load_schedule_file(path, [])
    assert "VEVENT" in info.value.message

    path.write_text(
        "BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:全天\nDTSTART;VALUE=DATE:20260907\nDTEND;VALUE=DATE:20260908\nEND:VEVENT\nEND:VCALENDAR\n",
        encoding="utf-8",
    )
    with pytest.raises(ImportFailure) as info:
        load_schedule_file(path, [])
    assert any("全天" in d for d in info.value.details)


# ---------------------------------------------------------------------------
# 考试导入
# ---------------------------------------------------------------------------

def test_exam_csv_utf8_and_filter(tmp_path):
    path = tmp_path / "exams.csv"
    path.write_text(
        "name,date\n"
        "期中考试,2027-04-15\n"
        "期末考试,2027/6/25\n"
        "开学摸底,2026-08-30\n"
        "坏日期,2027-13-40\n"
        ",2027-05-01\n",
        encoding="utf-8-sig",
    )
    data = load_exam_file(path)
    assert [(e.name, e.date) for e in data.exams] == [
        ("开学摸底", date(2026, 8, 30)),
        ("期中考试", date(2027, 4, 15)),
        ("期末考试", date(2027, 6, 25)),
    ]
    assert [e.date for e in data.exams] == sorted(e.date for e in data.exams)
    assert len(data.errors) == 2
    assert "第 5 行" in data.errors[0] and "第 6 行" in data.errors[1]

    future, past = exam_import_summary(data.exams, date(2026, 12, 31))
    assert [e.name for e in future] == ["期中考试", "期末考试"] and past == 1


def test_exam_csv_gbk_with_semicolon(tmp_path):
    path = tmp_path / "exams_gbk.csv"
    path.write_bytes("name;date\n期中考试;2027-04-15\n".encode("gbk"))
    data = load_exam_file(path)
    assert data.exams[0].name == "期中考试"


def test_exam_csv_header_error(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("科目,备注\n期中,2027-04-15\n", encoding="utf-8")
    with pytest.raises(ImportFailure) as info:
        load_exam_file(path)
    assert "name" in info.value.message and "date" in info.value.message
    assert "科目,备注" in info.value.message


def test_exam_json_list_and_object(tmp_path):
    path = tmp_path / "exams.json"
    path.write_text(json.dumps([
        {"name": "期中考试", "date": "2027-04-15"},
        {"考试名称": "模拟考", "考试日期": "2027-05-20"},
        {"name": "", "date": "2027-05-20"},
        {"name": "坏日期", "date": "abc"},
        "oops",
    ], ensure_ascii=False), encoding="utf-8")
    data = load_exam_file(path)
    assert [e.name for e in data.exams] == ["期中考试", "模拟考"]
    assert len(data.errors) == 3

    path.write_text(json.dumps({"exams": [{"name": "A", "date": "2027-01-01"}, {"name": "A", "date": "2027-01-01"}]}), encoding="utf-8")
    data = load_exam_file(path)
    assert len(data.exams) == 1 and any("重复" in w for w in data.warnings)


def test_exam_json_invalid_syntax(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text('[{"name": "x", "date": }]', encoding="utf-8")
    with pytest.raises(ImportFailure) as info:
        load_exam_file(path)
    assert "第 1 行" in info.value.message


def test_exam_excel_with_datetime_and_bad_row(tmp_path):
    path = _write_xlsx(tmp_path / "exams.xlsx", [
        ["考试安排表"],
        ["name", "date"],
        ["期中考试", datetime(2027, 4, 15)],
        ["期末考试", "2027-06-25"],
        ["坏日期", "not-a-date"],
        ["", "2027-05-01"],
    ], title="考试")
    data = load_exam_file(path)
    assert [(e.name, e.date) for e in data.exams] == [
        ("期中考试", date(2027, 4, 15)), ("期末考试", date(2027, 6, 25)),
    ]
    assert len(data.errors) == 2
    assert "第 5 行" in data.errors[0] and "第 6 行" in data.errors[1]


def test_exam_excel_unrecognized_header(tmp_path):
    path = _write_xlsx(tmp_path / "bad.xlsx", [["A", "B"], ["期中", "2027-04-15"]])
    with pytest.raises(ImportFailure) as info:
        load_exam_file(path)
    assert "name" in info.value.message and "date" in info.value.message


def test_exam_unsupported_suffix(tmp_path):
    path = tmp_path / "exams.txt"
    path.write_text("x", encoding="utf-8")
    with pytest.raises(ImportFailure):
        load_exam_file(path)

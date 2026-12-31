"""阶段一核心逻辑测试：解析、模型、课表状态、倒计时、配置。"""

from __future__ import annotations

import json
from datetime import date, datetime

import pytest

from app.config import (
    default_config,
    effective_shutdown_plan,
    load_config,
    normalize_config,
    save_config,
)
from app.countdowns import exam_countdown, gaokao_countdown, upcoming_exams
from app.models import Course, Exam, PeriodTime
from app.parsing import (
    ParseError,
    parse_date,
    parse_period,
    parse_time,
    parse_time_range,
    parse_weekday,
)
from app.schedule import get_course_status, match_course_by_time


# ---------------------------------------------------------------------------
# 解析工具
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("value", "expected"),
    [(1, 1), ("1", 1), ("周一", 1), ("星期一", 1), ("礼拜天", 7), ("周日", 7),
     ("Mon", 1), ("thursday", 4), (7, 7), ("周5", 5)],
)
def test_parse_weekday(value, expected):
    assert parse_weekday(value) == expected


@pytest.mark.parametrize("value", ["周八", 0, 8, "", None, "星期", "Funday", 1.5, True])
def test_parse_weekday_invalid(value):
    with pytest.raises(ParseError):
        parse_weekday(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(1, 1), ("第1节", 1), ("第一节", 1), ("第12节", 12), ("十二", 12), ("二十三", 23), (3.0, 3)],
)
def test_parse_period(value, expected):
    assert parse_period(value) == expected


@pytest.mark.parametrize("value", [0, "第0节", "abc", None, 1.5, True, ""])
def test_parse_period_invalid(value):
    with pytest.raises(ParseError):
        parse_period(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("8:00", "08:00"), ("08:00:30", "08:00"), ("8：05", "08:05"),
        ("8点30分", "08:30"), ("1430", "14:30"), (800, "08:00"),
        (0.5, "12:00"), (datetime(2026, 1, 1, 9, 5), "09:05"),
    ],
)
def test_parse_time(value, expected):
    assert parse_time(value) == expected


@pytest.mark.parametrize("value", ["25:00", "08:60", "", None, True, "abc", -1])
def test_parse_time_invalid(value):
    with pytest.raises(ParseError):
        parse_time(value)


def test_parse_time_range():
    assert parse_time_range("08:00-08:45") == ("08:00", "08:45")
    assert parse_time_range("8:00 ~ 8:45") == ("08:00", "08:45")
    assert parse_time_range("08:00至08:45") == ("08:00", "08:45")
    with pytest.raises(ParseError):
        parse_time_range("08:45-08:00")


@pytest.mark.parametrize(
    ("value", "expected"),
    [("2027-04-15", date(2027, 4, 15)), ("2027/4/5", date(2027, 4, 5)),
     ("2027年4月15日", date(2027, 4, 15)), ("20270415", date(2027, 4, 15)),
     ("2027-04-15T08:00:00", date(2027, 4, 15)), (date(2027, 4, 15), date(2027, 4, 15))],
)
def test_parse_date(value, expected):
    assert parse_date(value) == expected


def test_parse_date_invalid():
    with pytest.raises(ParseError):
        parse_date("2027-02-30")


# ---------------------------------------------------------------------------
# 模型
# ---------------------------------------------------------------------------

def test_course_normalizes_and_validates():
    course = Course("周一", "第1节", "  语文  ", "8:00", "8:45")
    assert course.to_dict() == {"weekday": 1, "period": 1, "name": "语文", "start": "08:00", "end": "08:45"}
    with pytest.raises(ValueError):
        Course(1, 1, "", "08:00", "08:45")
    with pytest.raises(ValueError):
        Course(1, 1, "语文", "08:45", "08:00")
    with pytest.raises(ValueError):
        PeriodTime(1, "08:50", "08:45")


def test_exam_model():
    exam = Exam("期中考试", "2027-04-15")
    assert exam.to_dict() == {"name": "期中考试", "date": "2027-04-15"}
    with pytest.raises(ValueError):
        Exam("  ", "2027-04-15")


# ---------------------------------------------------------------------------
# 课表查询
# ---------------------------------------------------------------------------

@pytest.fixture
def courses():
    return [
        Course(1, 1, "语文", "08:00", "08:45"),
        Course(1, 2, "数学", "08:55", "09:40"),
        Course(1, 3, "英语", "10:10", "10:55"),
        Course(4, 3, "物理", "10:10", "10:55"),
        Course(4, 4, "化学", "11:05", "11:50"),
        Course(5, 1, "生物", "08:00", "08:45"),
    ]


def test_status_before_school(courses):
    status = get_course_status(datetime(2027, 1, 4, 7, 30), courses)  # 周一
    assert status.current is None
    assert status.next_course.name == "语文"
    assert status.next_day_offset == 0
    assert status.next_start == datetime(2027, 1, 4, 8, 0)


def test_status_during_class(courses):
    status = get_course_status(datetime(2027, 1, 4, 8, 20), courses)
    assert status.current.name == "语文"
    assert status.current_end == datetime(2027, 1, 4, 8, 45)
    assert status.next_course.name == "数学"
    assert status.next_start == datetime(2027, 1, 4, 8, 55)


def test_status_exact_boundaries(courses):
    # 开始时刻算当前课程，结束时刻不算
    at_start = get_course_status(datetime(2027, 1, 4, 8, 0), courses)
    assert at_start.current.name == "语文"
    at_end = get_course_status(datetime(2027, 1, 4, 8, 45), courses)
    assert at_end.current is None
    assert at_end.next_course.name == "数学"


def test_status_after_school_goes_to_next_week(courses):
    # 周五 18:00 -> 下周一第 1 节
    status = get_course_status(datetime(2027, 1, 8, 18, 0), courses)
    assert status.current is None
    assert status.next_course.name == "语文"
    assert status.next_start == datetime(2027, 1, 11, 8, 0)
    assert status.next_day_offset == 3


def test_status_empty():
    status = get_course_status(datetime(2027, 1, 4, 8, 20), [])
    assert status.current is None and status.next_course is None
    assert status.next_start is None


def test_match_course_containment_and_bounds(courses):
    # 周四 10:30 -> 物理
    assert match_course_by_time(datetime(2027, 1, 7, 10, 30), courses).name == "物理"
    # 区间端点也算落在课程内（闭区间）
    assert match_course_by_time(datetime(2027, 1, 7, 10, 10), courses).name == "物理"
    assert match_course_by_time(datetime(2027, 1, 7, 11, 50), courses).name == "化学"


def test_match_course_nearest_fallback(courses):
    # 周四 09:00 不在任何课程内，离物理（10:10）比化学（11:05）近
    assert match_course_by_time(datetime(2027, 1, 7, 9, 0), courses).name == "物理"
    # 周四 17:00 下课很久，最近的是化学
    assert match_course_by_time(datetime(2027, 1, 7, 17, 0), courses).name == "化学"


def test_match_course_no_courses_that_day(courses):
    # 周二没有任何课
    assert match_course_by_time(datetime(2027, 1, 5, 10, 30), courses) is None


# ---------------------------------------------------------------------------
# 倒计时
# ---------------------------------------------------------------------------

def test_exam_countdown_none():
    result = exam_countdown([], date(2027, 4, 1))
    assert result.text == "暂无考试安排" and result.days is None


def test_exam_countdown_filters_past_and_sorts():
    exams = [
        Exam("已过期", "2027-03-01"),
        Exam("期末考试", "2027-06-25"),
        Exam("期中考试", "2027-04-15"),
    ]
    today = date(2027, 4, 1)
    assert [e.name for e in upcoming_exams(exams, today)] == ["期中考试", "期末考试"]
    result = exam_countdown(exams, today)
    assert result.text == "距下一次普通考试还有 14 天"
    assert result.exam.name == "期中考试"
    assert "期中考试" in result.detail and "4月15日" in result.detail


def test_exam_countdown_today():
    result = exam_countdown([Exam("期中考试", "2027-04-15"), Exam("期末考试", "2027-06-25")], date(2027, 4,15))
    assert result.text == "今天" and result.is_today and result.days == 0


def test_exam_countdown_same_day_multiple():
    result = exam_countdown([Exam("语文", "2027-04-15"), Exam("数学", "2027-04-15")], date(2027, 4, 15))
    assert result.text == "今天" and result.same_day_count == 2


def test_gaokao_before():
    result = gaokao_countdown(date(2027, 6, 1))
    assert result.text == "距高考还有 6 天"
    assert result.status == "before" and result.target_year == 2027
    assert result.start == date(2027, 6, 7) and result.end == date(2027, 6, 10)


def test_gaokao_during():
    assert gaokao_countdown(date(2027, 6, 7)).text == "高考进行中"
    assert gaokao_countdown(date(2027, 6, 10)).text == "高考进行中"


def test_gaokao_after_rolls_to_next_year():
    result = gaokao_countdown(date(2027, 6, 11))
    assert result.text.startswith("距高考还有 ")
    assert result.target_year == 2028 and result.start == date(2028, 6, 7)
    assert result.days == (date(2028, 6, 7) - date(2027, 6, 11)).days


def test_gaokao_custom_end_day():
    # 6 月 10 日仍算进行中（闭区间）
    assert gaokao_countdown(date(2027, 6, 10), end_month=6, end_day=10).text == "高考进行中"
    # 结束日改成 6 月 9 日后，6 月 10 日自动进入下一年倒计时
    result = gaokao_countdown(date(2027, 6, 10), end_month=6, end_day=9)
    assert result.text == "距高考还有 363 天"
    assert result.target_year == 2028
    assert "6月7日—6月9日" in result.detail
    with pytest.raises(ValueError):
        gaokao_countdown(date(2027, 6, 1), end_month=6, end_day=6)
    with pytest.raises(ValueError):
        gaokao_countdown(date(2027, 6, 1), end_month=2, end_day=30)


def test_gaokao_new_year_before():
    result = gaokao_countdown(date(2027, 1, 1))
    assert result.target_year == 2027 and result.days == 157


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

def test_default_config_plan():
    cfg = default_config()
    assert cfg["periods"][0]["start"] == "08:00"
    assert cfg["courses"] == [] and cfg["exams"] == []
    assert effective_shutdown_plan(cfg) == {
        "10:00": "跑操提醒后关机",
        "12:00": "每日定时关机",
        "21:00": "每日定时关机",
    }


def test_effective_plan_toggles():
    cfg = default_config()
    cfg["shutdown"]["enabled"] = False
    assert effective_shutdown_plan(cfg) == {"10:00": "跑操提醒后关机"}
    cfg["running"]["shutdown"] = False
    assert effective_shutdown_plan(cfg) == {}
    cfg["shutdown"]["enabled"] = True
    cfg["running"]["shutdown"] = True
    cfg["shutdown"]["times"] = ["21:00", "7:30", "21:00", "10:00"]
    assert effective_shutdown_plan(cfg) == {
        "07:30": "每日定时关机",
        "10:00": "跑操提醒后关机",
        "21:00": "每日定时关机",
    }


def test_normalize_fills_course_times_from_periods():
    cfg = normalize_config({
        "courses": [{"weekday": "周一", "period": "第2节", "name": "数学"}],
        "periods": [{"period": 2, "start": "08:55", "end": "09:40"}],
    })
    assert cfg["periods"] == [{"period": 2, "start": "08:55", "end": "09:40"}]
    assert cfg["courses"] == [{"weekday": 1, "period": 2, "name": "数学", "start": "08:55", "end": "09:40"}]


def test_normalize_drops_invalid_and_clamps():
    cfg = normalize_config({
        "courses": [{"weekday": 9, "period": 1, "name": "坏", "start": "08:00", "end": "08:45"}, "oops"],
        "exams": [{"name": "A", "date": "2027-01-01"}, {"name": "A", "date": "2027-01-01"}, {"name": "", "date": "x"}],
        "overlay": {"opacity": 5, "font_size": 100, "margin_top": -20},
        "cleanup": {"days": 0, "mode": "weird"},
        "gaokao": {"end_month": 5, "end_day": 1},
        "running": {"time": "bad"},
    })
    assert cfg["courses"] == []
    assert cfg["exams"] == [{"name": "A", "date": "2027-01-01"}]
    assert cfg["overlay"]["opacity"] == 1.0
    assert cfg["overlay"]["font_size"] == 24
    assert cfg["overlay"]["margin_top"] == 0
    assert cfg["cleanup"]["days"] == 1 and cfg["cleanup"]["mode"] == "daily"
    assert cfg["gaokao"] == {"end_month": 6, "end_day": 10}
    assert cfg["running"]["time"] == "10:00"


def test_save_load_roundtrip(tmp_path):
    path = tmp_path / "nested" / "config.json"
    cfg = default_config()
    cfg["courses"] = [Course(1, 1, "语文", "08:00", "08:45").to_dict()]
    cfg["exams"] = [{"name": "期中考试", "date": "2027-04-15"}]
    cfg["gaokao"] = {"end_month": 6, "end_day": 9}
    saved = save_config(cfg, path)
    assert path.exists() and saved["updated_at"]
    loaded = load_config(path)
    assert loaded["courses"] == cfg["courses"]
    assert loaded["exams"] == cfg["exams"]
    assert loaded["gaokao"] == {"end_month": 6, "end_day": 9}
    assert not path.with_name(path.name + ".tmp").exists()


def test_load_missing_returns_default(tmp_path):
    assert load_config(tmp_path / "missing.json") == default_config()


def test_load_corrupt_backs_up(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{broken json", encoding="utf-8")
    cfg = load_config(path)
    assert cfg["periods"]  # 默认配置
    assert not path.exists()
    backups = list(tmp_path.glob("config.corrupt-*.json"))
    assert len(backups) == 1
    assert "{broken json" in backups[0].read_text(encoding="utf-8")


def test_exam_list_json_shape():
    # 确认 JSON 配置可以包含空列表而不被默认值覆盖
    cfg = normalize_config({"periods": [], "courses": [], "exams": []})
    assert cfg["periods"] == [] and cfg["courses"] == [] and cfg["exams"] == []

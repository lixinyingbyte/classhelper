"""生成 examples/ 下的示范课表与考试文件，便于导入测试和课堂上手。

运行：python scripts/generate_examples.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from openpyxl import Workbook

from app.config import default_periods
from app.models import Course

EXAMPLES = ROOT / "examples"
PERIODS = default_periods()
PERIOD_MAP = {p["period"]: (p["start"], p["end"]) for p in PERIODS}

# 周一至周五的示范课表（8 节/天）
SCHEDULE: dict[int, list[str]] = {
    1: ["语文", "数学", "英语", "物理", "化学", "生物", "体育", "自习"],
    2: ["数学", "英语", "语文", "历史", "地理", "政治", "信息技术", "班会"],
    3: ["英语", "语文", "数学", "化学", "物理", "生物", "音乐", "美术"],
    4: ["物理", "化学", "语文", "数学", "英语", "历史", "地理", "体育"],
    5: ["化学", "生物", "数学", "英语", "语文", "物理", "信息技术", "社团活动"],
}
WEEKDAY_NAMES = {1: "周一", 2: "周二", 3: "周三", 4: "周四", 5: "周五"}
ICS_DAYS = {1: "MO", 2: "TU", 3: "WE", 4: "TH", 5: "FR"}

EXAMS = [
    {"name": "开学摸底考试", "date": "2026-08-30"},
    {"name": "期末考试", "date": "2027-01-18"},
    {"name": "期中考试", "date": "2027-04-15"},
    {"name": "模拟考试", "date": "2027-05-20"},
]


def all_courses() -> list[Course]:
    result: list[Course] = []
    for weekday, names in SCHEDULE.items():
        for index, name in enumerate(names, 1):
            start, end = PERIOD_MAP[index]
            result.append(Course(weekday, index, name, start, end))
    return result


def write_excel_detail(courses: list[Course]) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "课程明细"
    ws.append(["星期", "节次", "课程名称", "开始时间", "结束时间"])
    for course in sorted(courses, key=lambda c: (c.weekday, c.period)):
        ws.append([course.weekday_name, f"第{course.period}节", course.name, course.start, course.end])
    widths = [10, 10, 18, 12, 12]
    for index, width in enumerate(widths, 1):
        ws.column_dimensions[chr(64 + index)].width = width
    wb.save(EXAMPLES / "课程表_明细.xlsx")


def write_excel_matrix() -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "周课表"
    ws.append(["节次", "开始时间", "结束时间", "星期一", "星期二", "星期三", "星期四", "星期五"])
    for period in PERIODS:
        number = period["period"]
        row = [f"第{number}节", period["start"], period["end"]]
        for weekday in range(1, 6):
            row.append(SCHEDULE[weekday][number - 1])
        ws.append(row)
    for col, width in zip("ABCDEFGH", [10, 12, 12, 12, 12, 12, 12, 12]):
        ws.column_dimensions[col].width = width
    wb.save(EXAMPLES / "课程表_矩阵.xlsx")


def write_json_schedule(courses: list[Course]) -> None:
    payload = {
        "periods": PERIODS,
        "courses": [
            {"weekday": c.weekday, "period": c.period, "name": c.name, "start": c.start, "end": c.end}
            for c in sorted(courses, key=lambda c: (c.weekday, c.period))
        ],
    }
    (EXAMPLES / "课程表.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def write_ics(courses: list[Course]) -> None:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//573Helper//Classroom Schedule//CN",
        "CALSCALE:GREGORIAN",
        "X-WR-TIMEZONE:Asia/Shanghai",
    ]
    # 2026-09-07 是周一
    for weekday in range(1, 6):
        day = 7 + (weekday - 1)
        for course in sorted([c for c in courses if c.weekday == weekday], key=lambda c: c.period):
            start_dt = f"202609{day:02d}T{course.start.replace(':', '')}00"
            end_dt = f"202609{day:02d}T{course.end.replace(':', '')}00"
            lines += [
                "BEGIN:VEVENT",
                f"UID:573helper-{weekday}-{course.period}@demo",
                f"DTSTAMP:20260901T000000Z",
                f"SUMMARY:{course.name}",
                f"DTSTART;TZID=Asia/Shanghai:{start_dt}",
                f"DTEND;TZID=Asia/Shanghai:{end_dt}",
                f"RRULE:FREQ=WEEKLY;BYDAY={ICS_DAYS[weekday]};UNTIL=20270115T155959Z",
                "END:VEVENT",
            ]
    lines.append("END:VCALENDAR")
    (EXAMPLES / "课程表.ics").write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))


def write_exams() -> None:
    csv_lines = ["name,date"] + [f"{e['name']},{e['date']}" for e in EXAMS]
    (EXAMPLES / "考试.csv").write_text("\n".join(csv_lines) + "\n", encoding="utf-8-sig")
    (EXAMPLES / "考试.json").write_text(json.dumps(EXAMS, ensure_ascii=False, indent=2), encoding="utf-8")
    wb = Workbook()
    ws = wb.active
    ws.title = "考试安排"
    ws.append(["name", "date"])
    for exam in EXAMS:
        ws.append([exam["name"], exam["date"]])
    ws.column_dimensions["A"].width = 20
    ws.column_dimensions["B"].width = 14
    wb.save(EXAMPLES / "考试.xlsx")


def main() -> None:
    EXAMPLES.mkdir(parents=True, exist_ok=True)
    courses = all_courses()
    write_excel_detail(courses)
    write_excel_matrix()
    write_json_schedule(courses)
    write_ics(courses)
    write_exams()
    print(f"已生成示范文件到：{EXAMPLES}")
    for item in sorted(EXAMPLES.iterdir()):
        print(f"  - {item.name} ({item.stat().st_size} 字节)")


if __name__ == "__main__":
    main()

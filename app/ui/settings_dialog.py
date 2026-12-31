"""设置窗口：课表与作息、考试与高考、跑操与关机、展台与清理、悬浮窗五个页面。

窗口只编辑配置副本，点击“保存设置”并通过校验后才发出 ``settings_saved``；
取消、Esc 或关闭窗口都只是隐藏，不修改运行中的配置。
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from PySide6.QtCore import QDate, QTime, QTimer, Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from .. import paths
from ..automation.cache_cleaner import CleanupError, cleanup_cache
from ..automation.photo_archive import PhotoArchiver
from ..config import (
    clone_config,
    effective_shutdown_plan,
    normalize_config,
)
from ..countdowns import exam_import_summary, gaokao_countdown
from ..importers.common import ImportFailure
from ..importers.exam_import import load_exam_file
from ..importers.schedule_import import load_schedule_file
from ..models import Course, Exam, PeriodTime
from ..parsing import add_minutes, parse_date, parse_period, time_to_minutes, weekday_name
from .common import ResultListDialog, confirm_dialog, elide_middle, format_cleanup_report, make_button
from .icons import make_app_icon, make_brand_pixmap

LOG = logging.getLogger("helper573.settings")

NAV_ITEMS = ["课表与作息", "考试与高考", "跑操与关机", "展台与清理", "悬浮窗"]


def _qtime(hhmm: str) -> QTime:
    parsed = QTime.fromString(str(hhmm), "HH:mm")
    return parsed if parsed.isValid() else QTime(8, 0)


def _hhmm(edit: QTimeEdit) -> str:
    return edit.time().toString("HH:mm")


def _restyle(widget: QWidget) -> None:
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
        widget.update()


def _hint(text: str, parent: QWidget | None = None, object_name: str = "hintLabel") -> QLabel:
    label = QLabel(text, parent)
    label.setObjectName(object_name)
    label.setWordWrap(True)
    return label


class SettingsDialog(QDialog):
    settings_saved = Signal(dict)
    hidden_to_tray = Signal()

    def __init__(
        self,
        config: dict[str, Any],
        config_file: str | Path,
        parent: QWidget | None = None,
        task_status_text: str = "",
    ) -> None:
        super().__init__(parent)
        self.setObjectName("settingsDialog")
        self.setWindowTitle("573Helper 设置")
        self.setWindowIcon(make_app_icon())
        self.setModal(False)
        self.setMinimumSize(1010, 700)
        self.resize(1150, 830)

        self._config_file = Path(config_file)
        self._task_status_text = task_status_text or ""
        self._working: dict[str, Any] = normalize_config(clone_config(config))
        self._updating = False
        self._nav_buttons: list[QPushButton] = []
        self._pages: list[QScrollArea] = []

        self._build_ui()
        self.reload(config, task_status_text)

    # ================================================================== 框架
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 18)
        outer.setSpacing(14)

        # 顶部标题
        header = QHBoxLayout()
        header.setSpacing(12)
        logo = QLabel(self)
        logo.setPixmap(make_brand_pixmap(46))
        logo.setFixedSize(46, 46)
        header.addWidget(logo)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("573Helper 设置", self)
        title.setObjectName("appTitle")
        subtitle = QLabel("课程悬浮窗 · 考试倒计时 · 跑操提醒 · 定时关机 · 展台归档", self)
        subtitle.setObjectName("appSubtitle")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        header.addLayout(titles)
        header.addStretch(1)
        config_hint = QLabel(f"配置文件：{elide_middle(str(self._config_file), 58)}", self)
        config_hint.setObjectName("configHint")
        config_hint.setToolTip(str(self._config_file))
        config_hint.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(config_hint)
        outer.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(16)

        # 左侧导航
        sidebar = QFrame(self)
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(186)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(10, 14, 10, 10)
        side_layout.setSpacing(4)
        nav_title = QLabel("功能导航", sidebar)
        nav_title.setObjectName("navSectionLabel")
        side_layout.addWidget(nav_title)
        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        for index, text in enumerate(NAV_ITEMS):
            button = QPushButton(text, sidebar)
            button.setObjectName("navButton")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            self._nav_group.addButton(button, index)
            button.clicked.connect(lambda checked=False, i=index: self._select_page(i))
            side_layout.addWidget(button)
            self._nav_buttons.append(button)
        side_layout.addStretch(1)
        version = QLabel("573Helper v1.0.0\n设置保存在本机", sidebar)
        version.setObjectName("versionLabel")
        side_layout.addWidget(version)
        body.addWidget(sidebar)

        # 右侧页面
        self._stack = QStackedWidget(self)
        self._stack.setObjectName("pages")
        self._pages = [
            self._build_schedule_page(),
            self._build_exam_page(),
            self._build_reminder_page(),
            self._build_archive_page(),
            self._build_overlay_page(),
        ]
        for page in self._pages:
            self._stack.addWidget(page)
        body.addWidget(self._stack, 1)
        outer.addLayout(body, 1)

        # 底部操作栏
        footer = QHBoxLayout()
        footer.setSpacing(10)
        config_label = QLabel(f"配置文件：{elide_middle(str(self._config_file), 68)}", self)
        config_label.setObjectName("mutedLabel")
        config_label.setToolTip(str(self._config_file))
        footer.addWidget(config_label)
        footer.addStretch(1)
        cancel_button = make_button("取消", parent=self)
        cancel_button.clicked.connect(self._on_cancel)
        save_button = make_button("保存设置", "primary", parent=self)
        save_button.clicked.connect(self._on_save)
        footer.addWidget(cancel_button)
        footer.addWidget(save_button)
        outer.addLayout(footer)

        self._select_page(0)

    def _make_page(self) -> tuple[QScrollArea, QVBoxLayout]:
        content = QWidget()
        content.setObjectName("pageContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 10, 6)
        layout.setSpacing(14)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        return scroll, layout

    def _make_card(self, title: str, desc: str, parent: QWidget | None = None) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame(parent)
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 15, 18, 16)
        layout.setSpacing(9)
        title_label = QLabel(title, card)
        title_label.setObjectName("cardTitle")
        layout.addWidget(title_label)
        if desc:
            desc_label = QLabel(desc, card)
            desc_label.setObjectName("cardDesc")
            desc_label.setWordWrap(True)
            layout.addWidget(desc_label)
        return card, layout

    def _select_page(self, index: int) -> None:
        index = max(0, min(len(self._pages) - 1, index))
        self._stack.setCurrentIndex(index)
        if 0 <= index < len(self._nav_buttons):
            self._nav_buttons[index].setChecked(True)

    def _current_page(self) -> int:
        return self._stack.currentIndex()

    @staticmethod
    def _wrap_cell(widget: QWidget, margins: tuple[int, int, int, int] = (4, 3, 4, 3)) -> QWidget:
        holder = QWidget()
        layout = QHBoxLayout(holder)
        layout.setContentsMargins(*margins)
        layout.setSpacing(0)
        layout.addWidget(widget)
        return holder

    @staticmethod
    def _set_status(label: QLabel, text: str, kind: str) -> None:
        label.setObjectName(kind)
        label.setText(text)
        _restyle(label)

    # ================================================================== 页面一：课表
    def _build_schedule_page(self) -> QScrollArea:
        scroll, root = self._make_page()
        columns = QHBoxLayout()
        columns.setSpacing(14)

        left_card, left = self._make_card(
            "作息时间",
            "设置每节课的上课、下课时间。修改节次时间后，使用该节次的课程会同步更新。",
        )
        self._period_table = QTableWidget(0, 4, left_card)
        self._period_table.setHorizontalHeaderLabels(["节次", "开始", "结束", ""])
        self._period_table.setAlternatingRowColors(True)
        self._period_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._period_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._period_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._period_table.verticalHeader().setVisible(False)
        self._period_table.verticalHeader().setDefaultSectionSize(40)
        period_header = self._period_table.horizontalHeader()
        period_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        period_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        period_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        period_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self._period_table.setColumnWidth(3, 54)
        self._period_table.setMinimumHeight(300)
        left.addWidget(self._period_table, 1)
        add_period_button = make_button("添加节次", parent=left_card)
        add_period_button.clicked.connect(lambda checked=False: self._add_period())
        left.addWidget(add_period_button, 0, Qt.AlignmentFlag.AlignLeft)
        left.addWidget(_hint("新节次默认从最后一节结束时间后 10 分钟开始，时长 45 分钟，可在表格中直接修改。"))

        right_card, right = self._make_card(
            "课程安排",
            "支持导入 Excel / ICS / JSON，也可手动选择星期和节次添加课程。",
        )
        import_row = QHBoxLayout()
        import_row.setSpacing(8)
        for text, kind in (("导入 Excel", "excel"), ("导入 ICS", "ics"), ("导入 JSON", "json")):
            button = make_button(text, parent=right_card)
            button.clicked.connect(lambda checked=False, k=kind: self._import_schedule(k))
            import_row.addWidget(button)
        import_row.addStretch(1)
        right.addLayout(import_row)

        self._schedule_source_label = QLabel("", right_card)
        self._schedule_source_label.setObjectName("statusPlain")
        self._schedule_source_label.setWordWrap(True)
        right.addWidget(self._schedule_source_label)

        add_course_row = QHBoxLayout()
        add_course_row.setSpacing(8)
        self._course_weekday_combo = QComboBox(right_card)
        for weekday in range(1, 8):
            self._course_weekday_combo.addItem(weekday_name(weekday), weekday)
        self._course_weekday_combo.setMinimumWidth(86)
        self._course_period_combo = QComboBox(right_card)
        self._course_period_combo.setMinimumWidth(176)
        self._course_name_edit = QLineEdit(right_card)
        self._course_name_edit.setPlaceholderText("输入课程名称")
        self._course_name_edit.returnPressed.connect(self._add_course)
        add_course_button = make_button("添加", "primary", parent=right_card)
        add_course_button.clicked.connect(lambda checked=False: self._add_course())
        add_course_row.addWidget(self._course_weekday_combo, 0)
        add_course_row.addWidget(self._course_period_combo, 0)
        add_course_row.addWidget(self._course_name_edit, 1)
        add_course_row.addWidget(add_course_button, 0)
        right.addLayout(add_course_row)

        table_tip_row = QHBoxLayout()
        table_tip_row.addWidget(_hint("双击课程名称可修改，选中行可删除"))
        table_tip_row.addStretch(1)
        delete_course_button = make_button("删除所选", "linkDanger", parent=right_card)
        delete_course_button.clicked.connect(lambda checked=False: self._delete_selected_courses())
        table_tip_row.addWidget(delete_course_button)
        right.addLayout(table_tip_row)

        self._course_table = QTableWidget(0, 5, right_card)
        self._course_table.setHorizontalHeaderLabels(["星期", "节次", "课程名称", "开始", "结束"])
        self._course_table.setAlternatingRowColors(True)
        self._course_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._course_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._course_table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.SelectedClicked
        )
        self._course_table.verticalHeader().setVisible(False)
        self._course_table.verticalHeader().setDefaultSectionSize(38)
        course_header = self._course_table.horizontalHeader()
        course_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        course_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        course_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        course_header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        course_header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self._course_table.setMinimumHeight(280)
        self._course_table.itemChanged.connect(self._on_course_item_changed)
        right.addWidget(self._course_table, 1)

        columns.addWidget(left_card, 4)
        columns.addWidget(right_card, 6)
        root.addLayout(columns)
        return scroll

    def _periods(self) -> list[PeriodTime]:
        periods: list[PeriodTime] = []
        for item in self._working.get("periods", []):
            try:
                periods.append(PeriodTime.from_dict(item))
            except Exception as exc:  # noqa: BLE001
                LOG.warning("忽略无效作息项：%s", exc)
        periods.sort(key=lambda p: p.period)
        return periods

    def _set_periods(self, periods: list[PeriodTime]) -> None:
        self._working["periods"] = [p.to_dict() for p in sorted(periods, key=lambda x: x.period)]

    def _rebuild_period_table(self) -> None:
        previous = self._updating
        self._updating = True
        try:
            table = self._period_table
            periods = self._periods()
            table.clearContents()
            table.setRowCount(len(periods))
            for row, period in enumerate(periods):
                label_item = QTableWidgetItem(period.label)
                label_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                label_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                table.setItem(row, 0, label_item)

                start_edit = QTimeEdit()
                start_edit.setObjectName("periodStartEdit")
                start_edit.setDisplayFormat("HH:mm")
                start_edit.setTime(_qtime(period.start))
                start_edit.timeChanged.connect(
                    lambda value, p=period.period: self._on_period_time_changed(p, "start", value)
                )
                end_edit = QTimeEdit()
                end_edit.setObjectName("periodEndEdit")
                end_edit.setDisplayFormat("HH:mm")
                end_edit.setTime(_qtime(period.end))
                end_edit.timeChanged.connect(
                    lambda value, p=period.period: self._on_period_time_changed(p, "end", value)
                )
                table.setCellWidget(row, 1, self._wrap_cell(start_edit))
                table.setCellWidget(row, 2, self._wrap_cell(end_edit))

                remove_button = QPushButton("删除")
                remove_button.setObjectName("removeRowButton")
                remove_button.setCursor(Qt.CursorShape.PointingHandCursor)
                remove_button.clicked.connect(lambda checked=False, p=period.period: self._delete_period(p))
                table.setCellWidget(row, 3, self._wrap_cell(remove_button, (2, 2, 2, 2)))
        finally:
            self._updating = previous

    def _refresh_period_combo(self) -> None:
        combo = self._course_period_combo
        previous = combo.currentData()
        blockers = combo.blockSignals(True)
        combo.clear()
        periods = self._periods()
        for period in periods:
            combo.addItem(f"第{period.period}节 · {period.start}–{period.end}", period.period)
        if previous is not None:
            index = combo.findData(previous)
            combo.setCurrentIndex(index if index >= 0 else 0)
        elif periods:
            combo.setCurrentIndex(0)
        combo.blockSignals(blockers)
        combo.setEnabled(bool(periods))

    def _on_period_time_changed(self, period_no: int, which: str, value: QTime) -> None:
        if self._updating:
            return
        hhmm = value.toString("HH:mm")
        periods = self._periods()
        target = next((p for p in periods if p.period == period_no), None)
        if target is None:
            return
        start = hhmm if which == "start" else target.start
        end = hhmm if which == "end" else target.end
        if start >= end:
            QMessageBox.warning(self, "时间无效", f"第{period_no}节的结束时间必须晚于开始时间（当前：{start}–{end}）。")
            self._rebuild_period_table()
            return
        updated = PeriodTime(period_no, start, end)
        self._set_periods([updated if p.period == period_no else p for p in periods])
        for course in self._working["courses"]:
            if int(course.get("period", 0)) == period_no:
                course["start"], course["end"] = updated.start, updated.end
        self._refresh_period_combo()
        self._rebuild_course_table()
        self._update_schedule_source_label()

    def _add_period(self) -> None:
        if self._updating:
            return
        periods = self._periods()
        if periods:
            last = periods[-1]
            start_minutes = min(time_to_minutes(last.end) + 10, 23 * 60 + 45)
            end_minutes = min(start_minutes + 45, 23 * 60 + 59)
            start = f"{start_minutes // 60:02d}:{start_minutes % 60:02d}"
            end = f"{end_minutes // 60:02d}:{end_minutes % 60:02d}"
            next_period = max(p.period for p in periods) + 1
        else:
            start, end, next_period = "08:00", "08:45", 1
        if start >= end:
            QMessageBox.warning(self, "无法添加节次", "时间已接近午夜，无法再安排新的节次。")
            return
        periods.append(PeriodTime(next_period, start, end))
        self._set_periods(periods)
        self._rebuild_period_table()
        self._refresh_period_combo()

    def _delete_period(self, period_no: int) -> None:
        used = sum(1 for c in self._working["courses"] if int(c.get("period", 0)) == period_no)
        if used:
            QMessageBox.information(
                self, "无法删除节次",
                f"第{period_no}节仍被 {used} 门课程使用，请先删除或调整这些课程。",
            )
            return
        periods = [p for p in self._periods() if p.period != period_no]
        self._set_periods(periods)
        self._rebuild_period_table()
        self._refresh_period_combo()

    def _rebuild_course_table(self) -> None:
        previous = self._updating
        self._updating = True
        try:
            table = self._course_table
            courses = sorted(
                self._working.get("courses", []),
                key=lambda c: (int(c.get("weekday", 1)), str(c.get("start", "")), int(c.get("period", 0)), str(c.get("name", ""))),
            )
            self._working["courses"] = courses
            table.clearContents()
            table.setRowCount(len(courses))
            for row, course in enumerate(courses):
                values = [
                    weekday_name(int(course["weekday"])),
                    f"第{int(course['period'])}节",
                    str(course["name"]),
                    str(course["start"]),
                    str(course["end"]),
                ]
                for col, text in enumerate(values):
                    item = QTableWidgetItem(text)
                    flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
                    if col == 2:
                        flags |= Qt.ItemFlag.ItemIsEditable
                    item.setFlags(flags)
                    if col != 2:
                        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    table.setItem(row, col, item)
            # 导入后若当前选中的节次不存在了，回退到第一项
            if courses and self._course_period_combo.currentIndex() < 0:
                self._course_period_combo.setCurrentIndex(0)
        finally:
            self._updating = previous

    def _on_course_item_changed(self, item: QTableWidgetItem) -> None:
        if self._updating or item.column() != 2:
            return
        row = item.row()
        courses = self._working.get("courses", [])
        if row < 0 or row >= len(courses):
            return
        normalized = " ".join(item.text().split())
        if not normalized:
            QMessageBox.warning(self, "课程名称不能为空", "课程名称不能为空，已恢复为原来的名称。")
            QTimer.singleShot(0, self._rebuild_course_table)
            return
        courses[row]["name"] = normalized
        if item.text() != normalized:
            self._updating = True
            item.setText(normalized)
            self._updating = False

    def _add_course(self, *_args) -> None:
        if self._updating:
            return
        name = " ".join(self._course_name_edit.text().split())
        if not name:
            QMessageBox.warning(self, "缺少课程名称", "请先输入课程名称，例如“语文”。")
            self._course_name_edit.setFocus()
            return
        weekday = self._course_weekday_combo.currentData()
        period_no = self._course_period_combo.currentData()
        if weekday is None or period_no is None:
            QMessageBox.warning(self, "缺少节次", "当前没有可用节次，请先在左侧添加作息时间。")
            return
        period = next((p for p in self._periods() if p.period == int(period_no)), None)
        if period is None:
            return
        courses = self._working["courses"]
        if any(int(c["weekday"]) == int(weekday) and int(c["period"]) == int(period_no) and c["name"] == name for c in courses):
            QMessageBox.information(self, "课程已存在", f"{weekday_name(int(weekday))} 第{period_no}节的“{name}”已经存在。")
            return
        courses.append({
            "weekday": int(weekday), "period": int(period_no), "name": name,
            "start": period.start, "end": period.end,
        })
        self._course_name_edit.clear()
        self._refresh_period_combo()
        self._rebuild_course_table()
        self._update_schedule_source_label()
        self._course_name_edit.setFocus()

    def _delete_selected_courses(self) -> None:
        rows = sorted({index.row() for index in self._course_table.selectionModel().selectedRows()}, reverse=True)
        if not rows:
            QMessageBox.information(self, "未选择课程", "请先在表格中选中要删除的课程行。")
            return
        courses = self._working["courses"]
        for row in rows:
            if 0 <= row < len(courses):
                courses.pop(row)
        self._rebuild_course_table()
        self._update_schedule_source_label()

    def _update_schedule_source_label(self) -> None:
        count = len(self._working.get("courses", []))
        source = self._working.get("schedule", {})
        path_text = str(source.get("source_path", "")).strip()
        if path_text:
            path = Path(path_text)
            imported_at = str(source.get("last_import", "")).replace("T", " ")[:16]
            state = "" if path.exists() else "（原文件已不存在，课表已保存在配置中）"
            text = f"最近导入：{path.name} · {imported_at or '时间未知'} · 当前共 {count} 门课程{state}"
            self._set_status(self._schedule_source_label, text, "statusInfo" if path.exists() else "statusWarn")
        else:
            self._set_status(self._schedule_source_label, f"当前课表：手动编辑 · 共 {count} 门课程", "statusPlain")

    def _import_schedule(self, kind: str) -> None:
        filters = {
            "excel": "Excel 课表 (*.xlsx *.xlsm)",
            "ics": "ICS 日历课表 (*.ics)",
            "json": "JSON 课表 (*.json)",
        }
        titles = {"excel": "选择 Excel 课表", "ics": "选择 ICS 课表", "json": "选择 JSON 课表"}
        source_path = str(self._working.get("schedule", {}).get("source_path", ""))
        start_dir = str(Path(source_path).parent) if source_path and Path(source_path).parent.exists() else str(Path.home())
        selected, _ = QFileDialog.getOpenFileName(self, titles.get(kind, "选择课表"), start_dir, filters.get(kind, "所有文件 (*.*)"))
        if not selected:
            return
        try:
            data = load_schedule_file(selected, self._periods(), kind)
        except ImportFailure as exc:
            LOG.warning("课表导入失败：%s（%s）", selected, exc.full_message().replace("\n", " "))
            QMessageBox.critical(self, "课表导入失败", f"文件：{selected}\n\n{exc.full_message()}")
            return
        except Exception as exc:  # noqa: BLE001
            LOG.exception("课表导入出现未预期错误：%s", selected)
            QMessageBox.critical(self, "课表导入失败", f"文件：{selected}\n\n发生未预期错误：{exc}")
            return

        previous = self._updating
        self._updating = True
        try:
            self._set_periods(data.period_list())
            self._working["courses"] = [course.to_dict() for course in data.courses]
            self._working["schedule"]["source_path"] = str(Path(selected))
            self._working["schedule"]["source_type"] = data.source_type or kind
            self._working["schedule"]["last_import"] = datetime.now().isoformat(timespec="seconds")
            self._rebuild_period_table()
            self._refresh_period_combo()
            self._rebuild_course_table()
        finally:
            self._updating = previous
        self._update_schedule_source_label()
        LOG.info(
            "课表导入成功：%s，课程 %d 门，跳过 %d 条，提示 %d 条",
            selected, len(data.courses), len(data.errors), len(data.warnings),
        )

        summary = f"已从《{Path(selected).name}》导入 {len(data.courses)} 门课程，作息表共 {len(data.periods)} 节。"
        if data.sheet_name:
            summary += f"\n工作表：{data.sheet_name}"
        summary += "\n点击“保存设置”后写入配置并立即刷新悬浮窗。"
        box = QMessageBox(self)
        box.setWindowTitle("导入完成" if not (data.errors or data.warnings) else "导入完成（有跳过项）")
        box.setIcon(QMessageBox.Icon.Information if not (data.errors or data.warnings) else QMessageBox.Icon.Warning)
        if data.errors or data.warnings:
            box.setText(summary + f"\n跳过 {len(data.errors)} 条无效记录，另有 {len(data.warnings)} 条提示。")
            details = []
            if data.errors:
                details.append("【跳过的记录】")
                details.extend(data.errors[:50])
            if data.warnings:
                details.append("")
                details.append("【提示】")
                details.extend(data.warnings[:50])
            box.setDetailedText("\n".join(details))
        else:
            box.setText(summary)
        box.exec()

    # ================================================================== 页面二：考试
    def _build_exam_page(self) -> QScrollArea:
        scroll, root = self._make_page()
        columns = QHBoxLayout()
        columns.setSpacing(14)

        left_card, left = self._make_card(
            "普通考试",
            "导入 CSV / JSON / Excel，或手动添加。导入时自动过滤已过期考试，并按日期升序排列。",
        )
        import_row = QHBoxLayout()
        import_row.setSpacing(8)
        for text, kind in (("导入 CSV", "csv"), ("导入 JSON", "json"), ("导入 Excel", "excel")):
            button = make_button(text, parent=left_card)
            button.clicked.connect(lambda checked=False, k=kind: self._import_exams(k))
            import_row.addWidget(button)
        import_row.addStretch(1)
        left.addLayout(import_row)

        self._exam_name_edit = QLineEdit(left_card)
        self._exam_name_edit.setPlaceholderText("考试名称，例如：期中考试")
        self._exam_name_edit.returnPressed.connect(self._add_exam)
        left.addWidget(self._exam_name_edit)
        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        date_label = QLabel("考试日期", left_card)
        date_label.setObjectName("fieldLabel")
        self._exam_date_edit = QDateEdit(left_card)
        self._exam_date_edit.setCalendarPopup(True)
        self._exam_date_edit.setDisplayFormat("yyyy-MM-dd")
        self._exam_date_edit.setMinimumDate(QDate.currentDate())
        self._exam_date_edit.setDate(QDate.currentDate().addDays(30))
        add_row.addWidget(date_label)
        add_row.addWidget(self._exam_date_edit)
        add_row.addStretch(1)
        add_exam_button = make_button("添加考试", "primary", parent=left_card)
        add_exam_button.clicked.connect(lambda checked=False: self._add_exam())
        add_row.addWidget(add_exam_button)
        left.addLayout(add_row)

        self._exam_empty_label = QLabel("暂无普通考试。导入文件或在上方添加后会显示在这里。", left_card)
        self._exam_empty_label.setObjectName("mutedLabel")
        self._exam_empty_label.setWordWrap(True)
        left.addWidget(self._exam_empty_label)

        self._exam_table = QTableWidget(0, 3, left_card)
        self._exam_table.setHorizontalHeaderLabels(["考试名称", "日期", ""])
        self._exam_table.setAlternatingRowColors(True)
        self._exam_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._exam_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._exam_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._exam_table.verticalHeader().setVisible(False)
        self._exam_table.verticalHeader().setDefaultSectionSize(38)
        exam_header = self._exam_table.horizontalHeader()
        exam_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        exam_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        exam_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self._exam_table.setColumnWidth(2, 58)
        self._exam_table.setMinimumHeight(270)
        left.addWidget(self._exam_table, 1)

        right_card, right = self._make_card(
            "高考倒计时规则",
            "高考不进入普通考试列表，由内置规则动态计算，不会重复显示。",
        )
        rule_frame = QFrame(right_card)
        rule_frame.setObjectName("inlineHint")
        rule_layout = QVBoxLayout(rule_frame)
        rule_layout.setContentsMargins(12, 10, 12, 10)
        rule_label = QLabel(
            "开始时间：每年 6 月 7 日（固定，不写死年份）\n"
            "结束时间：默认 6 月 10 日，可按实际安排修改；结束日当天仍显示“高考进行中”\n"
            "结束之后：自动进入下一年 6 月 7 日的倒计时",
            rule_frame,
        )
        rule_label.setObjectName("inlineHintText")
        rule_label.setWordWrap(True)
        rule_layout.addWidget(rule_label)
        right.addWidget(rule_frame)

        end_row = QHBoxLayout()
        end_row.setSpacing(8)
        end_label = QLabel("结束日：", right_card)
        end_label.setObjectName("fieldLabel")
        self._gaokao_month = QComboBox(right_card)
        self._gaokao_month.addItem("6 月", 6)
        self._gaokao_month.addItem("7 月", 7)
        self._gaokao_month.setMinimumWidth(84)
        self._gaokao_day = QSpinBox(right_card)
        self._gaokao_day.setRange(1, 31)
        self._gaokao_day.setValue(10)
        self._gaokao_day.setSuffix(" 日")
        self._gaokao_day.setMinimumWidth(86)
        self._gaokao_month.currentIndexChanged.connect(lambda _index: self._update_gaokao_preview())
        self._gaokao_day.valueChanged.connect(lambda _value: self._update_gaokao_preview())
        end_row.addWidget(end_label)
        end_row.addWidget(self._gaokao_month)
        end_row.addWidget(self._gaokao_day)
        end_row.addStretch(1)
        right.addLayout(end_row)
        right.addWidget(_hint("结束日不能早于 6 月 7 日；若日期无效，保存时会提示并阻止提交。"))

        preview_frame = QFrame(right_card)
        preview_frame.setObjectName("inlineHint")
        preview_layout = QVBoxLayout(preview_frame)
        preview_layout.setContentsMargins(14, 12, 14, 12)
        preview_layout.setSpacing(3)
        preview_title = QLabel("按今天的日期预览", preview_frame)
        preview_title.setObjectName("fieldLabel")
        self._gaokao_preview_main = QLabel("", preview_frame)
        self._gaokao_preview_main.setWordWrap(True)
        self._gaokao_preview_main.setStyleSheet("font-size: 23px; font-weight: 700; color: #1D4ED8;")
        self._gaokao_preview_detail = QLabel("", preview_frame)
        self._gaokao_preview_detail.setObjectName("mutedLabel")
        self._gaokao_preview_detail.setWordWrap(True)
        preview_layout.addWidget(preview_title)
        preview_layout.addSpacing(4)
        preview_layout.addWidget(self._gaokao_preview_main)
        preview_layout.addWidget(self._gaokao_preview_detail)
        right.addWidget(preview_frame)

        format_frame = QFrame(right_card)
        format_frame.setObjectName("inlineHint")
        format_layout = QVBoxLayout(format_frame)
        format_layout.setContentsMargins(12, 10, 12, 10)
        format_layout.setSpacing(4)
        format_title = QLabel("考试文件格式示例", format_frame)
        format_title.setObjectName("fieldLabel")
        format_text = QLabel(
            "CSV：第一行 name,date；之后每行“期中考试,2027-04-15”\n"
            "JSON：[{\"name\":\"期中考试\",\"date\":\"2027-04-15\"}]\n"
            "Excel：第一行表头包含 name、date，第二行起为数据",
            format_frame,
        )
        format_text.setObjectName("inlineHintText")
        format_text.setWordWrap(True)
        format_layout.addWidget(format_title)
        format_layout.addWidget(format_text)
        right.addWidget(format_frame)
        right.addStretch(1)

        columns.addWidget(left_card, 5)
        columns.addWidget(right_card, 5)
        root.addLayout(columns)
        return scroll

    def _rebuild_exam_table(self) -> None:
        previous = self._updating
        self._updating = True
        try:
            exams = sorted(self._working.get("exams", []), key=lambda e: (str(e.get("date", "")), str(e.get("name", ""))))
            self._working["exams"] = exams
            table = self._exam_table
            table.clearContents()
            table.setRowCount(len(exams))
            for row, exam in enumerate(exams):
                name_item = QTableWidgetItem(str(exam["name"]))
                name_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                date_item = QTableWidgetItem(str(exam["date"]))
                date_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                date_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                table.setItem(row, 0, name_item)
                table.setItem(row, 1, date_item)
                remove_button = QPushButton("删除")
                remove_button.setObjectName("removeRowButton")
                remove_button.setCursor(Qt.CursorShape.PointingHandCursor)
                remove_button.clicked.connect(lambda checked=False, index=row: self._delete_exam(index))
                table.setCellWidget(row, 2, self._wrap_cell(remove_button, (2, 2, 2, 2)))
            self._exam_empty_label.setVisible(not exams)
            table.setVisible(bool(exams))
        finally:
            self._updating = previous

    def _add_exam(self, *_args) -> None:
        if self._updating:
            return
        name = " ".join(self._exam_name_edit.text().split())
        if not name:
            QMessageBox.warning(self, "缺少考试名称", "请先输入考试名称，例如“期中考试”。")
            self._exam_name_edit.setFocus()
            return
        qdate = self._exam_date_edit.date()
        exam_date = date(qdate.year(), qdate.month(), qdate.day())
        if exam_date < date.today():
            QMessageBox.warning(self, "考试日期已过期", "考试日期不能早于今天；已经过去的考试不会出现在倒计时中。")
            return
        if any(e["name"] == name and e["date"] == exam_date.isoformat() for e in self._working["exams"]):
            QMessageBox.information(self, "考试已存在", f"“{name}”（{exam_date.isoformat()}）已经在列表中。")
            return
        self._working["exams"].append({"name": name, "date": exam_date.isoformat()})
        self._exam_name_edit.clear()
        self._rebuild_exam_table()

    def _delete_exam(self, index: int) -> None:
        exams = self._working.get("exams", [])
        if 0 <= index < len(exams):
            exams.pop(index)
            self._rebuild_exam_table()

    def _import_exams(self, kind: str) -> None:
        filters = {
            "csv": "CSV 考试文件 (*.csv)",
            "json": "JSON 考试文件 (*.json)",
            "excel": "Excel 考试文件 (*.xlsx *.xlsm)",
        }
        titles = {"csv": "选择 CSV 考试文件", "json": "选择 JSON 考试文件", "excel": "选择 Excel 考试文件"}
        source_path = str(self._working.get("exam_source_path", ""))
        start_dir = str(Path(source_path).parent) if source_path and Path(source_path).parent.exists() else str(Path.home())
        selected, _ = QFileDialog.getOpenFileName(self, titles.get(kind, "选择考试文件"), start_dir, filters.get(kind, "所有文件 (*.*)"))
        if not selected:
            return
        try:
            data = load_exam_file(selected, kind)
        except ImportFailure as exc:
            LOG.warning("考试导入失败：%s（%s）", selected, exc.full_message().replace("\n", " "))
            QMessageBox.critical(self, "考试导入失败", f"文件：{selected}\n\n{exc.full_message()}")
            return
        except Exception as exc:  # noqa: BLE001
            LOG.exception("考试导入出现未预期错误：%s", selected)
            QMessageBox.critical(self, "考试导入失败", f"文件：{selected}\n\n发生未预期错误：{exc}")
            return

        today = date.today()
        future, past_count = exam_import_summary(data.exams, today)
        if not future:
            box = QMessageBox(self)
            box.setWindowTitle("没有可导入的考试")
            box.setIcon(QMessageBox.Icon.Information)
            box.setText(
                f"共读取 {len(data.exams)} 场考试，但全部早于今天（{today.isoformat()}），已全部过滤，现有考试保持不变。"
            )
            if data.errors:
                box.setDetailedText("\n".join(data.errors[:50]))
            box.exec()
            return

        previous = self._updating
        self._updating = True
        try:
            self._working["exams"] = [exam.to_dict() for exam in future]
            self._working["exam_source_path"] = str(Path(selected))
            self._working["exam_last_import"] = datetime.now().isoformat(timespec="seconds")
            self._rebuild_exam_table()
        finally:
            self._updating = previous
        LOG.info("考试导入成功：%s，未过期 %d 场，过滤过期 %d 场，跳过 %d 条",
                 selected, len(future), past_count, len(data.errors))

        box = QMessageBox(self)
        has_issues = bool(data.errors or data.warnings)
        box.setWindowTitle("导入完成（有跳过项）" if has_issues else "导入完成")
        box.setIcon(QMessageBox.Icon.Warning if has_issues else QMessageBox.Icon.Information)
        text = f"已从《{Path(selected).name}》导入 {len(future)} 场未过期考试。"
        if past_count:
            text += f"\n已自动过滤 {past_count} 场过期考试。"
        if data.errors:
            text += f"\n跳过 {len(data.errors)} 条无效记录（详见“显示详细信息”）。"
        text += "\n点击“保存设置”后生效并刷新倒计时。"
        box.setText(text)
        details = []
        if data.errors:
            details.append("【跳过的记录】")
            details.extend(data.errors[:50])
        if data.warnings:
            details.append("")
            details.append("【提示】")
            details.extend(data.warnings[:50])
        if details:
            box.setDetailedText("\n".join(details))
        box.exec()

    def _update_gaokao_preview(self) -> None:
        if not hasattr(self, "_gaokao_preview_main"):
            return
        month = int(self._gaokao_month.currentData() or 6)
        day = int(self._gaokao_day.value())
        try:
            result = gaokao_countdown(date.today(), month, day)
        except ValueError as exc:
            self._gaokao_preview_main.setText("结束日无效")
            self._gaokao_preview_detail.setText(str(exc))
            return
        self._gaokao_preview_main.setText(result.text)
        self._gaokao_preview_detail.setText(result.detail)

    # ================================================================== 页面三：跑操与关机
    def _build_reminder_page(self) -> QScrollArea:
        scroll, root = self._make_page()
        columns = QHBoxLayout()
        columns.setSpacing(14)

        left_card, left = self._make_card(
            "跑操提醒",
            "每天到点提醒学校跑操：悬浮窗高亮横幅 + 系统托盘通知，可选声音提醒。",
        )
        self._running_enabled = QCheckBox("启用每日跑操提醒", left_card)
        self._running_enabled.toggled.connect(lambda _checked: self._update_plan_preview())
        left.addWidget(self._running_enabled)

        time_row = QHBoxLayout()
        time_row.setSpacing(8)
        running_time_label = QLabel("提醒时间", left_card)
        running_time_label.setObjectName("fieldLabel")
        self._running_time = QTimeEdit(left_card)
        self._running_time.setDisplayFormat("HH:mm")
        self._running_time.setTime(QTime(10, 0))
        self._running_time.timeChanged.connect(lambda _value: self._update_plan_preview())
        running_time_label.setBuddy(self._running_time)
        time_row.addWidget(running_time_label)
        time_row.addWidget(self._running_time)
        time_row.addStretch(1)
        left.addLayout(time_row)

        self._running_sound = QCheckBox("声音提醒（蜂鸣提示音）", left_card)
        self._running_shutdown = QCheckBox("提醒后自动关机（通过任务计划程序执行）", left_card)
        self._running_shutdown.toggled.connect(lambda _checked: self._update_plan_preview())
        left.addWidget(self._running_sound)
        left.addWidget(self._running_shutdown)

        hint_frame = QFrame(left_card)
        hint_frame.setObjectName("inlineHint")
        hint_layout = QVBoxLayout(hint_frame)
        hint_layout.setContentsMargins(12, 10, 12, 10)
        hint_text = QLabel(
            "· 同一台电脑同一天只提醒一次，重启软件也不会重复弹窗。\n"
            "· 提醒本身由软件进程触发；若软件未运行，则不会有跑操提醒。\n"
            "· 勾选“提醒后自动关机”后，跑操时间会注册为每日关机任务（shutdown /s /f /t 60），"
            "由 Windows 任务计划程序执行，软件退出后依然生效；关机前 60 秒可运行 shutdown /a 取消。",
            hint_frame,
        )
        hint_text.setObjectName("inlineHintText")
        hint_text.setWordWrap(True)
        hint_layout.addWidget(hint_text)
        left.addWidget(hint_frame)
        left.addStretch(1)

        right_card, right = self._make_card(
            "定时关机",
            "把每日关机时间注册到 Windows 任务计划程序；软件退出后任务仍然有效。",
        )
        self._shutdown_enabled = QCheckBox("启用定时关机", right_card)
        self._shutdown_enabled.toggled.connect(lambda _checked: self._update_plan_preview())
        right.addWidget(self._shutdown_enabled)

        times_label = QLabel("每日关机时间", right_card)
        times_label.setObjectName("fieldLabel")
        right.addWidget(times_label)

        self._shutdown_rows_host = QWidget(right_card)
        self._shutdown_rows_layout = QVBoxLayout(self._shutdown_rows_host)
        self._shutdown_rows_layout.setContentsMargins(0, 0, 0, 0)
        self._shutdown_rows_layout.setSpacing(6)
        right.addWidget(self._shutdown_rows_host)

        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        self._shutdown_add_time = QTimeEdit(right_card)
        self._shutdown_add_time.setDisplayFormat("HH:mm")
        self._shutdown_add_time.setTime(QTime(18, 0))
        add_time_button = make_button("添加时间", parent=right_card)
        add_time_button.clicked.connect(lambda checked=False: self._add_shutdown_time())
        add_row.addWidget(self._shutdown_add_time)
        add_row.addWidget(add_time_button)
        add_row.addStretch(1)
        right.addLayout(add_row)

        self._plan_preview = QLabel("", right_card)
        self._plan_preview.setObjectName("planPreview")
        self._plan_preview.setWordWrap(True)
        right.addWidget(self._plan_preview)

        right.addWidget(_hint(
            "关机命令：shutdown /s /f /t 60（60 秒内可用 shutdown /a 取消）。"
            "关闭对应功能并保存设置后，不再需要的 573Helper 关机任务会被删除；其他软件的任务不会受影响。"
        ))
        self._task_status_label = QLabel("", right_card)
        self._task_status_label.setObjectName("mutedLabel")
        self._task_status_label.setWordWrap(True)
        right.addWidget(self._task_status_label)
        right.addStretch(1)

        columns.addWidget(left_card, 5)
        columns.addWidget(right_card, 5)
        root.addLayout(columns)
        return scroll

    def _rebuild_shutdown_rows(self) -> None:
        layout = self._shutdown_rows_layout
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        times = sorted({str(t) for t in self._working.get("shutdown", {}).get("times", [])})
        self._working["shutdown"]["times"] = times
        if not times:
            empty = QLabel("暂未添加定时关机时间。", self._shutdown_rows_host)
            empty.setObjectName("mutedLabel")
            layout.addWidget(empty)
            return
        for hhmm in times:
            row = QFrame(self._shutdown_rows_host)
            row.setObjectName("inlineHint")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(12, 5, 8, 5)
            row_layout.setSpacing(8)
            dot = QLabel("●", row)
            dot.setStyleSheet("color: #2563EB; font-size: 10px;")
            label = QLabel(hhmm, row)
            label.setStyleSheet("font-size: 15px; font-weight: 700; color: #0F172A;")
            remove_button = make_button("移除", "linkDanger", parent=row)
            remove_button.clicked.connect(lambda checked=False, t=hhmm: self._remove_shutdown_time(t))
            row_layout.addWidget(dot)
            row_layout.addWidget(label)
            row_layout.addStretch(1)
            row_layout.addWidget(remove_button)
            layout.addWidget(row)

    def _add_shutdown_time(self) -> None:
        if self._updating:
            return
        hhmm = _hhmm(self._shutdown_add_time)
        times = list(self._working["shutdown"]["times"])
        if hhmm in times:
            QMessageBox.information(self, "时间已存在", f"定时关机时间 {hhmm} 已经存在。")
            return
        times.append(hhmm)
        self._working["shutdown"]["times"] = sorted(set(times))
        self._rebuild_shutdown_rows()
        self._update_plan_preview()

    def _remove_shutdown_time(self, hhmm: str) -> None:
        self._working["shutdown"]["times"] = [t for t in self._working["shutdown"]["times"] if t != hhmm]
        self._rebuild_shutdown_rows()
        self._update_plan_preview()

    def _update_plan_preview(self) -> None:
        if not hasattr(self, "_plan_preview"):
            return
        probe = {
            "running": {
                "enabled": self._running_enabled.isChecked(),
                "time": _hhmm(self._running_time),
                "shutdown": self._running_shutdown.isChecked(),
            },
            "shutdown": {
                "enabled": self._shutdown_enabled.isChecked(),
                "times": list(self._working.get("shutdown", {}).get("times", [])),
            },
        }
        plan = effective_shutdown_plan(probe)
        if plan:
            detail = "、".join(f"{t}（{reason}）" for t, reason in plan.items())
            self._plan_preview.setText(f"当前生效的关机时间：{detail}")
        else:
            self._plan_preview.setText("当前生效的关机时间：无（不会注册任何关机任务）")

    # ================================================================== 页面四：展台与清理
    def _build_archive_page(self) -> QScrollArea:
        scroll, root = self._make_page()

        card, layout = self._make_card(
            "希沃展台照片归档",
            "自动监控希沃展台照片目录：新照片等待写入稳定后，按拍摄时间匹配当天课程，归档到“归档根目录/YYYY-MM-DD/课程名/原文件名”。",
        )
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)

        source_label = QLabel("展台照片目录", card)
        source_label.setObjectName("fieldLabel")
        self._source_dir_edit = QLineEdit(card)
        self._source_dir_edit.setPlaceholderText("留空则自动检测 D:\\EasiCameraPhoto、C:\\EasiCameraPhoto、图片\\展台照片")
        self._source_dir_edit.textChanged.connect(lambda _text: self._update_weixiao_status())
        detect_button = make_button("自动检测", parent=card)
        detect_button.clicked.connect(lambda checked=False: self._auto_detect_weixiao())
        browse_source_button = make_button("浏览…", parent=card)
        browse_source_button.clicked.connect(lambda checked=False: self._browse_source_dir())
        grid.addWidget(source_label, 0, 0)
        grid.addWidget(self._source_dir_edit, 0, 1)
        grid.addWidget(detect_button, 0, 2)
        grid.addWidget(browse_source_button, 0, 3)

        self._weixiao_status_label = QLabel("", card)
        self._weixiao_status_label.setObjectName("statusPlain")
        self._weixiao_status_label.setWordWrap(True)
        grid.addWidget(self._weixiao_status_label, 1, 0, 1, 4)

        archive_label = QLabel("归档根目录", card)
        archive_label.setObjectName("fieldLabel")
        self._archive_dir_edit = QLineEdit(card)
        self._archive_dir_edit.setPlaceholderText(f"留空使用默认：{paths.default_archive_dir()}")
        archive_default_button = make_button("使用默认", parent=card)
        archive_default_button.clicked.connect(lambda checked=False: self._archive_dir_edit.clear())
        browse_archive_button = make_button("浏览…", parent=card)
        browse_archive_button.clicked.connect(lambda checked=False: self._browse_archive_dir())
        grid.addWidget(archive_label, 2, 0)
        grid.addWidget(self._archive_dir_edit, 2, 1)
        grid.addWidget(archive_default_button, 2, 2)
        grid.addWidget(browse_archive_button, 2, 3)
        layout.addLayout(grid)

        options_row = QHBoxLayout()
        options_row.setSpacing(18)
        self._watch_enabled = QCheckBox("自动监控新照片并按课表归档", card)
        self._archive_dry_run = QCheckBox("归档试运行（只记录日志，不移动照片）", card)
        options_row.addWidget(self._watch_enabled)
        options_row.addWidget(self._archive_dry_run)
        options_row.addStretch(1)
        layout.addLayout(options_row)

        scan_row = QHBoxLayout()
        scan_row.setSpacing(10)
        scan_button = make_button("扫描现有图片并归档…", parent=card)
        scan_button.clicked.connect(lambda checked=False: self._run_archive_scan_now())
        scan_hint = _hint("按当前表单中的目录与课表处理目录里已有的图片；试运行只列出计划，不移动文件。")
        scan_row.addWidget(scan_button, 0)
        scan_row.addWidget(scan_hint, 1)
        layout.addLayout(scan_row)
        root.addWidget(card)

        clean_card, clean = self._make_card(
            "过期缓存清理",
            "只清理展台照片目录中修改时间超过保留天数的图片；非图片文件、最近 1 小时内修改的文件自动跳过。",
        )
        clean_row = QHBoxLayout()
        clean_row.setSpacing(8)
        self._cleanup_enabled = QCheckBox("启用清理", clean_card)
        self._cleanup_mode = QComboBox(clean_card)
        self._cleanup_mode.addItem("每天定时", "daily")
        self._cleanup_mode.addItem("软件启动时", "startup")
        self._cleanup_mode.currentIndexChanged.connect(lambda _index: self._on_cleanup_mode_changed())
        mode_label = QLabel("执行方式", clean_card)
        mode_label.setObjectName("fieldLabel")
        clean_time_label = QLabel("时间", clean_card)
        clean_time_label.setObjectName("fieldLabel")
        self._cleanup_time = QTimeEdit(clean_card)
        self._cleanup_time.setDisplayFormat("HH:mm")
        self._cleanup_time.setTime(QTime(22, 30))
        keep_label = QLabel("保留", clean_card)
        keep_label.setObjectName("fieldLabel")
        self._cleanup_days = QSpinBox(clean_card)
        self._cleanup_days.setRange(1, 3650)
        self._cleanup_days.setValue(30)
        self._cleanup_days.setSuffix(" 天")
        self._cleanup_days.setMinimumWidth(88)
        clean_row.addWidget(self._cleanup_enabled)
        clean_row.addSpacing(6)
        clean_row.addWidget(mode_label)
        clean_row.addWidget(self._cleanup_mode)
        clean_row.addWidget(clean_time_label)
        clean_row.addWidget(self._cleanup_time)
        clean_row.addWidget(keep_label)
        clean_row.addWidget(self._cleanup_days)
        clean_row.addStretch(1)
        clean.addLayout(clean_row)

        clean_action_row = QHBoxLayout()
        clean_action_row.setSpacing(10)
        self._cleanup_dry_run = QCheckBox("清理试运行（只输出待删除清单，不真正删除）", clean_card)
        clean_action_row.addWidget(self._cleanup_dry_run)
        clean_action_row.addStretch(1)
        run_cleanup_button = make_button("立即执行清理…", parent=clean_card)
        run_cleanup_button.clicked.connect(lambda checked=False: self._run_cleanup_now())
        clean_action_row.addWidget(run_cleanup_button)
        clean.addLayout(clean_action_row)

        self._cleanup_hint = _hint(
            "默认开启试运行。关闭试运行前请先用“立即执行清理…”确认待删除清单；真实清理时单个文件删除失败会记录日志并继续处理其他文件。",
            clean_card,
        )
        clean.addWidget(self._cleanup_hint)
        root.addWidget(clean_card)
        root.addStretch(1)
        return scroll

    def _detect_weixiao_dir(self) -> Path | None:
        for candidate in paths.default_weixiao_candidates():
            try:
                if candidate.is_dir():
                    return candidate
            except OSError:
                continue
        return None

    def _resolved_source_dir(self) -> Path | None:
        text = self._source_dir_edit.text().strip()
        if text:
            return Path(text).expanduser()
        return self._detect_weixiao_dir()

    def _resolved_archive_root(self) -> Path:
        text = self._archive_dir_edit.text().strip()
        return Path(text).expanduser() if text else paths.default_archive_dir()

    def _update_weixiao_status(self) -> None:
        if not hasattr(self, "_weixiao_status_label"):
            return
        text = self._source_dir_edit.text().strip()
        if text:
            candidate = Path(text).expanduser()
            if candidate.is_dir():
                self._set_status(self._weixiao_status_label, f"已指定展台照片目录：{candidate}", "statusOk")
            else:
                self._set_status(
                    self._weixiao_status_label,
                    f"指定的目录不存在：{candidate}。请检查路径，或点击“自动检测”/“浏览…”重新选择。",
                    "statusWarn",
                )
            return
        detected = self._detect_weixiao_dir()
        if detected is not None:
            self._set_status(
                self._weixiao_status_label,
                f"自动检测到希沃展台目录：{detected}。输入框保持为空时会自动使用该目录。",
                "statusOk",
            )
        else:
            self._set_status(
                self._weixiao_status_label,
                "未检测到 D:\\EasiCameraPhoto、C:\\EasiCameraPhoto 或 图片\\展台照片，请手动指定目录。",
                "statusWarn",
            )

    def _auto_detect_weixiao(self) -> None:
        detected = self._detect_weixiao_dir()
        candidates_text = "\n".join(str(p) for p in paths.default_weixiao_candidates())
        if detected is None:
            QMessageBox.information(
                self, "未找到展台照片目录",
                f"已依次检查以下目录，均不存在：\n{candidates_text}\n\n请点击“浏览…”手动指定目录。",
            )
            return
        self._source_dir_edit.setText(str(detected))
        self._update_weixiao_status()

    def _browse_source_dir(self) -> None:
        current = self._source_dir_edit.text().strip()
        if current and Path(current).expanduser().is_dir():
            start = str(Path(current).expanduser())
        else:
            detected = self._detect_weixiao_dir()
            start = str(detected) if detected else str(Path.home())
        selected = QFileDialog.getExistingDirectory(self, "选择希沃展台照片目录", start)
        if selected:
            self._source_dir_edit.setText(selected)

    def _browse_archive_dir(self) -> None:
        root = self._resolved_archive_root()
        start = str(root if root.is_dir() else (root.parent if root.parent.is_dir() else Path.home()))
        selected = QFileDialog.getExistingDirectory(self, "选择展台归档根目录", start)
        if selected:
            self._archive_dir_edit.setText(selected)

    def _on_cleanup_mode_changed(self) -> None:
        mode = self._cleanup_mode.currentData()
        if hasattr(self, "_cleanup_time"):
            self._cleanup_time.setEnabled(mode == "daily")
            if hasattr(self, "_cleanup_hint"):
                if mode == "startup":
                    self._cleanup_hint.setText(
                        "当前为“软件启动时”执行：每次启动软件后清理一次。默认开启试运行；真实清理时单个文件失败会记录日志并继续。"
                    )
                else:
                    self._cleanup_hint.setText(
                        "当前为“每天定时”执行：到点清理一次，同一天不会重复。默认开启试运行；真实清理时单个文件失败会记录日志并继续。"
                    )

    def _validate_archive_paths(self, source: Path | None, archive_root: Path) -> str | None:
        if archive_root.exists() and not archive_root.is_dir():
            return f"归档根目录不是文件夹：{archive_root}"
        if source is None:
            return None
        try:
            source_res = source.resolve(strict=False)
            archive_res = archive_root.resolve(strict=False)
        except OSError:
            return None
        if archive_res == source_res or archive_res.is_relative_to(source_res):
            return (
                "归档根目录不能与展台照片目录相同，也不能位于展台照片目录内部，否则新归档的照片会被再次监控。\n"
                f"展台照片目录：{source}\n归档根目录：{archive_root}"
            )
        return None

    def _run_archive_scan_now(self) -> None:
        source = self._resolved_source_dir()
        if source is None:
            QMessageBox.warning(self, "缺少展台照片目录", "请先指定展台照片目录，或点击“自动检测”。")
            return
        if not source.is_dir():
            QMessageBox.warning(self, "目录不可用", f"展台照片目录不存在或不是文件夹：\n{source}")
            return
        archive_root = self._resolved_archive_root()
        error = self._validate_archive_paths(source, archive_root)
        if error:
            QMessageBox.warning(self, "归档路径无效", error)
            return
        dry_run = self._archive_dry_run.isChecked()
        if not dry_run and not confirm_dialog(
            self,
            "确认真实归档",
            f"当前未启用归档试运行。\n\n将把以下目录中的现有图片真实移动到归档目录：\n{source}\n→ {archive_root}\n\n是否继续？",
            confirm_text="继续真实移动",
            cancel_text="取消",
            danger=True,
            icon="warning",
        ):
            return
        try:
            courses = [Course.from_dict(item) for item in self._working.get("courses", [])]
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "课表数据无效", f"无法读取当前课表中的课程：{exc}")
            return
        archiver = PhotoArchiver(courses, archive_root, dry_run=dry_run)
        try:
            results = archiver.scan_existing(source)
        except Exception as exc:  # noqa: BLE001
            LOG.exception("扫描归档现有图片时发生未预期错误")
            QMessageBox.critical(self, "扫描归档失败", f"扫描归档目录时发生未预期错误：{exc}")
            return
        if not results:
            QMessageBox.information(self, "没有图片", f"目录中没有可处理的图片：\n{source}")
            return
        planned = sum(1 for r in results if r.status == "planned")
        moved = sum(1 for r in results if r.status == "moved")
        skipped = sum(1 for r in results if r.status == "skipped")
        errors = sum(1 for r in results if r.status == "error")
        if dry_run:
            summary = f"试运行：计划归档 {planned} 张，跳过 {skipped} 张，读取失败 {errors} 张。未移动任何文件。"
        else:
            summary = f"真实归档：已移动 {moved} 张，跳过 {skipped} 张，失败 {errors} 张。"
        tags = {"planned": "[计划]", "moved": "[已归档]", "skipped": "[跳过]", "error": "[失败]"}
        lines = []
        for result in results:
            target = result.dest if result.dest is not None else Path("（无目标）")
            origin = "filename" if result.time_source == "filename" else ("mtime" if result.time_source == "mtime" else "-")
            lines.append(
                f"{tags.get(result.status, result.status)} {result.source} -> {target} ｜ 匹配：{result.course_name or '-'} ｜ 时间来源：{origin} ｜ {result.message}"
            )
        LOG.info("手动扫描归档（dry_run=%s）：%s", dry_run, summary)
        ResultListDialog(
            "扫描归档结果（试运行）" if dry_run else "扫描归档结果",
            summary,
            lines,
            note="试运行不会创建目录或移动文件；确认结果无误后，可在本页取消勾选“归档试运行”再执行真实归档。",
            parent=self,
        ).exec()

    def _run_cleanup_now(self) -> None:
        source = self._resolved_source_dir()
        if source is None:
            QMessageBox.warning(self, "缺少展台照片目录", "请先指定展台照片目录，或点击“自动检测”。")
            return
        if not source.is_dir():
            QMessageBox.warning(self, "目录不可用", f"展台照片目录不存在或不是文件夹：\n{source}")
            return
        days = int(self._cleanup_days.value())
        dry_run = self._cleanup_dry_run.isChecked()
        min_age = int(self._working.get("cleanup", {}).get("min_age_minutes", 60))
        if not dry_run and not confirm_dialog(
            self,
            "确认真实清理",
            f"当前未启用清理试运行。\n\n将永久删除以下目录中修改时间超过 {days} 天的图片（非图片与最近 1 小时内修改的文件会被跳过）：\n{source}\n\n是否继续？",
            confirm_text="继续真实删除",
            cancel_text="取消",
            danger=True,
            icon="warning",
        ):
            return
        try:
            result = cleanup_cache(source, days=days, dry_run=dry_run, min_age_minutes=min_age)
        except CleanupError as exc:
            QMessageBox.warning(self, "无法清理", str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            LOG.exception("手动清理缓存时发生未预期错误")
            QMessageBox.critical(self, "清理失败", f"执行清理时发生未预期错误：{exc}")
            return
        summary, lines, note = format_cleanup_report(result)
        LOG.info("手动清理缓存（dry_run=%s）：%s", dry_run, summary.replace("\n", "；"))
        ResultListDialog(
            "缓存清理结果（试运行）" if dry_run else "缓存清理结果",
            summary,
            lines,
            note=note,
            parent=self,
        ).exec()

    # ================================================================== 页面五：悬浮窗
    def _build_overlay_page(self) -> QScrollArea:
        scroll, root = self._make_page()
        card, layout = self._make_card(
            "悬浮窗外观",
            "悬浮窗固定在主屏幕右上角，无边框置顶，不进入任务栏和 Alt+Tab；内容每分钟自动刷新，跨天自动更新倒计时。",
        )
        self._overlay_visible = QCheckBox("在桌面右上角显示悬浮窗", card)
        layout.addWidget(self._overlay_visible)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        grid.setColumnStretch(2, 1)

        opacity_label = QLabel("背景不透明度", card)
        opacity_label.setObjectName("fieldLabel")
        opacity_row = QHBoxLayout()
        opacity_row.setSpacing(10)
        self._opacity_slider = QSlider(Qt.Orientation.Horizontal, card)
        self._opacity_slider.setRange(35, 100)
        self._opacity_slider.setSingleStep(1)
        self._opacity_slider.setPageStep(5)
        self._opacity_slider.setMinimumWidth(240)
        self._opacity_value = QLabel("90%", card)
        self._opacity_value.setMinimumWidth(44)
        self._opacity_value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._opacity_slider.valueChanged.connect(lambda value: self._opacity_value.setText(f"{int(value)}%"))
        opacity_row.addWidget(self._opacity_slider, 1)
        opacity_row.addWidget(self._opacity_value)
        grid.addWidget(opacity_label, 0, 0)
        grid.addLayout(opacity_row, 0, 1, 1, 2)

        font_label = QLabel("字体大小", card)
        font_label.setObjectName("fieldLabel")
        self._font_size_spin = QSpinBox(card)
        self._font_size_spin.setRange(10, 24)
        self._font_size_spin.setSuffix(" px")
        self._font_size_spin.setMinimumWidth(100)
        grid.addWidget(font_label, 1, 0)
        grid.addWidget(self._font_size_spin, 1, 1)
        grid.addWidget(_hint("默认 13 px；教室远距离观看建议 14–18 px。"), 1, 2)

        top_label = QLabel("距屏幕顶部", card)
        top_label.setObjectName("fieldLabel")
        self._margin_top_spin = QSpinBox(card)
        self._margin_top_spin.setRange(0, 400)
        self._margin_top_spin.setSuffix(" px")
        self._margin_top_spin.setMinimumWidth(100)
        grid.addWidget(top_label, 2, 0)
        grid.addWidget(self._margin_top_spin, 2, 1)
        grid.addWidget(_hint("保留屏幕可用区域（不含任务栏）的上边距。"), 2, 2)

        right_label = QLabel("距屏幕右侧", card)
        right_label.setObjectName("fieldLabel")
        self._margin_right_spin = QSpinBox(card)
        self._margin_right_spin.setRange(0, 400)
        self._margin_right_spin.setSuffix(" px")
        self._margin_right_spin.setMinimumWidth(100)
        grid.addWidget(right_label, 3, 0)
        grid.addWidget(self._margin_right_spin, 3, 1)
        grid.addWidget(_hint("数值越大，悬浮窗离屏幕右边缘越远。"), 3, 2)
        layout.addLayout(grid)

        preview = QFrame(card)
        preview.setObjectName("inlineHint")
        preview_layout = QVBoxLayout(preview)
        preview_layout.setContentsMargins(12, 11, 12, 11)
        preview_layout.setSpacing(4)
        preview_title = QLabel("推荐搭配", preview)
        preview_title.setObjectName("fieldLabel")
        preview_text = QLabel(
            "不透明度 90% · 字体 13 px · 上边距 18 px · 右边距 18 px\n"
            "保存设置后立即生效；悬浮窗不会抢占讲台软件焦点，点击托盘菜单可随时隐藏或显示。",
            preview,
        )
        preview_text.setObjectName("inlineHintText")
        preview_text.setWordWrap(True)
        preview_layout.addWidget(preview_title)
        preview_layout.addWidget(preview_text)
        layout.addWidget(preview)
        root.addWidget(card)
        root.addStretch(1)
        return scroll

    # ================================================================== 载入与保存
    def reload(self, config: dict[str, Any], task_status_text: str = "") -> None:
        """用最新运行配置重置全部控件（每次打开设置窗口时调用）。"""
        self._task_status_text = task_status_text or ""
        self._working = normalize_config(clone_config(config))
        today = date.today()
        # 只保留未过期考试（配置里可能残留以前导入的旧考试）
        upcoming = []
        for item in self._working.get("exams", []):
            try:
                if parse_date(item["date"]) >= today:
                    upcoming.append(item)
            except Exception:  # noqa: BLE001
                continue
        self._working["exams"] = upcoming

        self._updating = True
        try:
            # 页一：课表
            self._rebuild_period_table()
            self._refresh_period_combo()
            self._rebuild_course_table()
            self._update_schedule_source_label()

            # 页二：考试与高考
            self._exam_name_edit.clear()
            self._exam_date_edit.setMinimumDate(QDate.currentDate())
            self._exam_date_edit.setDate(QDate.currentDate().addDays(30))
            self._rebuild_exam_table()
            gaokao = self._working.get("gaokao", {})
            month = int(gaokao.get("end_month", 6))
            day = int(gaokao.get("end_day", 10))
            month_index = self._gaokao_month.findData(month)
            if month_index < 0:
                self._gaokao_month.addItem(f"{month} 月", month)
                month_index = self._gaokao_month.findData(month)
            self._gaokao_month.setCurrentIndex(month_index)
            self._gaokao_day.setValue(max(1, min(31, day)))

            # 页三：跑操与关机
            running = self._working.get("running", {})
            shutdown = self._working.get("shutdown", {})
            self._running_enabled.setChecked(bool(running.get("enabled", True)))
            self._running_time.setTime(_qtime(str(running.get("time", "10:00"))))
            self._running_sound.setChecked(bool(running.get("sound", True)))
            self._running_shutdown.setChecked(bool(running.get("shutdown", True)))
            self._shutdown_enabled.setChecked(bool(shutdown.get("enabled", True)))
            self._shutdown_add_time.setTime(QTime(18, 0))
            self._rebuild_shutdown_rows()
            if self._task_status_text:
                self._task_status_label.setText("上次任务同步：" + self._task_status_text.replace("\n", "；"))
                self._task_status_label.setObjectName("statusWarn" if "失败" in self._task_status_text else "statusPlain")
                _restyle(self._task_status_label)
            else:
                self._task_status_label.setText("任务计划程序状态：保存设置后将自动同步。")
                self._task_status_label.setObjectName("mutedLabel")
                _restyle(self._task_status_label)

            # 页四：展台与清理
            archive = self._working.get("archive", {})
            cleanup = self._working.get("cleanup", {})
            self._source_dir_edit.setText(str(archive.get("source_dir", "")))
            self._archive_dir_edit.setText(str(archive.get("archive_dir", "")))
            self._watch_enabled.setChecked(bool(archive.get("watch_enabled", True)))
            self._archive_dry_run.setChecked(bool(archive.get("dry_run", True)))
            self._cleanup_enabled.setChecked(bool(cleanup.get("enabled", False)))
            mode_index = self._cleanup_mode.findData(str(cleanup.get("mode", "daily")))
            self._cleanup_mode.setCurrentIndex(mode_index if mode_index >= 0 else 0)
            self._cleanup_time.setTime(_qtime(str(cleanup.get("time", "22:30"))))
            self._cleanup_days.setValue(int(cleanup.get("days", 30)))
            self._cleanup_dry_run.setChecked(bool(cleanup.get("dry_run", True)))

            # 页五：悬浮窗
            overlay = self._working.get("overlay", {})
            self._overlay_visible.setChecked(bool(overlay.get("visible", True)))
            self._opacity_slider.setValue(int(round(float(overlay.get("opacity", 0.90)) * 100)))
            self._opacity_value.setText(f"{self._opacity_slider.value()}%")
            self._font_size_spin.setValue(int(overlay.get("font_size", 13)))
            self._margin_top_spin.setValue(int(overlay.get("margin_top", 18)))
            self._margin_right_spin.setValue(int(overlay.get("margin_right", 18)))

            self._select_page(0)
        finally:
            self._updating = False

        self._update_weixiao_status()
        self._on_cleanup_mode_changed()
        self._update_plan_preview()
        self._update_gaokao_preview()

    def _collect_config(self) -> dict[str, Any]:
        cfg = clone_config(self._working)
        cfg["periods"] = [p.to_dict() for p in self._periods()]
        cfg["courses"] = [dict(c) for c in sorted(
            cfg.get("courses", []),
            key=lambda c: (int(c["weekday"]), str(c["start"]), int(c["period"]), str(c["name"])),
        )]
        cfg["exams"] = [dict(e) for e in sorted(cfg.get("exams", []), key=lambda e: (str(e["date"]), str(e["name"])))]
        cfg["gaokao"] = {
            "end_month": int(self._gaokao_month.currentData() or 6),
            "end_day": int(self._gaokao_day.value()),
        }
        cfg["running"]["enabled"] = self._running_enabled.isChecked()
        cfg["running"]["time"] = _hhmm(self._running_time)
        cfg["running"]["sound"] = self._running_sound.isChecked()
        cfg["running"]["shutdown"] = self._running_shutdown.isChecked()
        cfg["shutdown"]["enabled"] = self._shutdown_enabled.isChecked()
        cfg["shutdown"]["times"] = sorted({str(t) for t in cfg["shutdown"].get("times", [])})
        cfg["archive"]["source_dir"] = self._source_dir_edit.text().strip()
        cfg["archive"]["archive_dir"] = self._archive_dir_edit.text().strip()
        cfg["archive"]["watch_enabled"] = self._watch_enabled.isChecked()
        cfg["archive"]["dry_run"] = self._archive_dry_run.isChecked()
        cfg["cleanup"]["enabled"] = self._cleanup_enabled.isChecked()
        cfg["cleanup"]["mode"] = str(self._cleanup_mode.currentData() or "daily")
        cfg["cleanup"]["time"] = _hhmm(self._cleanup_time)
        cfg["cleanup"]["days"] = int(self._cleanup_days.value())
        cfg["cleanup"]["dry_run"] = self._cleanup_dry_run.isChecked()
        cfg["overlay"]["visible"] = self._overlay_visible.isChecked()
        cfg["overlay"]["opacity"] = round(self._opacity_slider.value() / 100.0, 2)
        cfg["overlay"]["font_size"] = int(self._font_size_spin.value())
        cfg["overlay"]["margin_top"] = int(self._margin_top_spin.value())
        cfg["overlay"]["margin_right"] = int(self._margin_right_spin.value())
        return normalize_config(cfg)

    def _on_save(self) -> None:
        if self._updating:
            return
        # 高考结束日校验
        month = int(self._gaokao_month.currentData() or 6)
        day = int(self._gaokao_day.value())
        try:
            gaokao_countdown(date.today(), month, day)
        except ValueError as exc:
            QMessageBox.warning(self, "高考结束日无效", f"{exc}。\n请修改“考试与高考”页中的结束日。")
            self._select_page(1)
            return
        # 归档路径校验
        source = self._resolved_source_dir()
        archive_root = self._resolved_archive_root()
        error = self._validate_archive_paths(source, archive_root)
        if error:
            QMessageBox.warning(self, "归档路径无效", error)
            self._select_page(3)
            return
        try:
            cfg = self._collect_config()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "配置校验失败", f"保存前校验配置时发现问题：{exc}")
            return
        self._working = cfg
        self.settings_saved.emit(cfg)
        self.hide()

    def _on_cancel(self) -> None:
        self.hide()

    def reject(self) -> None:  # Esc 键：隐藏而不是销毁
        self.hide()

    def closeEvent(self, event: QCloseEvent) -> None:  # 关闭主窗口时最小化到托盘
        event.ignore()
        self.hide()
        self.hidden_to_tray.emit()


__all__ = ["SettingsDialog"]

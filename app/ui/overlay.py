"""右上角无边框悬浮窗：当前课程、下一节、普通考试与高考倒计时。

- 窗口标志：Tool + Frameless + StaysOnTop + DoesNotAcceptFocus，不进入任务栏/Alt+Tab，
  显示时不激活窗口（WA_ShowWithoutActivating），Windows 下再用 SetWindowPos(SWP_NOACTIVATE) 加固。
- 半透明深色玻璃卡片，透明度、字号、上/右边距均由设置控制。
- 倒计时每分钟由控制器调用 ``refresh``；也支持传入指定时间方便预览与测试。
"""

from __future__ import annotations

import ctypes
import logging
import math
import sys
from datetime import datetime

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QScreen
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..config import default_config
from ..countdowns import exam_countdown, gaokao_countdown
from ..models import Course, Exam
from ..parsing import weekday_name
from ..schedule import course_day_label, get_course_status
from .icons import make_brand_pixmap

LOG = logging.getLogger("helper573.overlay")
RUNNING_ALERT_MS = 10 * 60 * 1000


def _build_overlay_qss(font_size: int, opacity: float) -> str:
    fs = int(font_size)
    alpha = int(round(max(0.0, min(1.0, opacity)) * 255))
    return f"""
QFrame#card {{
    background-color: rgba(15, 23, 42, {alpha});
    border: 1px solid rgba(255, 255, 255, 34);
    border-radius: 18px;
}}
QLabel#brandTitle {{
    color: rgba(226, 232, 240, 235);
    font-size: {fs}px;
    font-weight: 600;
}}
QLabel#clockLabel {{
    color: #FFFFFF;
    font-size: {fs + 5}px;
    font-weight: 700;
}}
QLabel#dateLabel {{
    color: #94A3B8;
    font-size: {max(10, fs - 1)}px;
}}
QLabel#sectionLabel {{
    color: #93C5FD;
    font-size: {max(10, fs - 2)}px;
    font-weight: 600;
}}
QLabel#currentTag {{
    color: #86EFAC;
    font-size: {max(10, fs - 2)}px;
    font-weight: 600;
}}
QLabel#nextTag {{
    color: #BFDBFE;
    font-size: {max(10, fs - 2)}px;
    font-weight: 600;
}}
QLabel#currentName {{
    color: #FFFFFF;
    font-size: {fs + 8}px;
    font-weight: 700;
}}
QLabel#currentMeta {{
    color: #94A3B8;
    font-size: {max(10, fs - 1)}px;
}}
QLabel#nextName {{
    color: #F1F5F9;
    font-size: {fs + 3}px;
    font-weight: 600;
}}
QLabel#nextMeta {{
    color: #94A3B8;
    font-size: {max(10, fs - 1)}px;
}}
QFrame#divider {{
    background-color: rgba(255, 255, 255, 22);
    border: none;
    max-height: 1px;
    min-height: 1px;
}}
QFrame#countdownBox {{
    background-color: rgba(255, 255, 255, 12);
    border: 1px solid rgba(255, 255, 255, 16);
    border-radius: 12px;
}}
QLabel#examBadge {{
    color: #BFDBFE;
    background-color: rgba(59, 130, 246, 70);
    border-radius: 6px;
    padding: 3px 6px;
    font-size: {max(10, fs - 2)}px;
    font-weight: 600;
}}
QLabel#gaokaoBadge {{
    color: #FDE68A;
    background-color: rgba(245, 158, 11, 60);
    border-radius: 6px;
    padding: 3px 6px;
    font-size: {max(10, fs - 2)}px;
    font-weight: 600;
}}
QLabel#examMain, QLabel#gaokaoMain {{
    color: #FFFFFF;
    font-size: {fs + 1}px;
    font-weight: 700;
}}
QLabel#examDetail, QLabel#gaokaoDetail {{
    color: #94A3B8;
    font-size: {max(10, fs - 2)}px;
}}
QFrame#alertBanner {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #F97316, stop:1 #EF4444);
    border: none;
    border-radius: 12px;
}}
QLabel#alertTitle {{
    color: #FFFFFF;
    font-size: {fs + 2}px;
    font-weight: 700;
}}
QLabel#alertDetail {{
    color: rgba(255, 255, 255, 235);
    font-size: {max(10, fs - 1)}px;
}}
"""


class OverlayWindow(QWidget):
    def __init__(self, config: dict | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("overlayWindow")
        self.setWindowTitle("573Helper 悬浮窗")
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow, True)
        self.setStyleSheet("QWidget#overlayWindow { background: transparent; }")

        self._overlay_cfg: dict = dict((config or default_config())["overlay"])
        self._courses: list[Course] = []
        self._exams: list[Exam] = []
        self._gaokao_end: tuple[int, int] = (6, 10)
        self._alert_token = 0
        self._last_tooltip = "573Helper 课程助手"
        self._bound_screens: list[QScreen] = []
        self._card_width = 388

        self._build_ui()
        self._bind_screen_signals()
        self.update_config(config or default_config())

    # ------------------------------------------------------------------ 构建界面
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(0)

        self._card = QFrame(self)
        self._card.setObjectName("card")
        self._card.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        shadow = QGraphicsDropShadowEffect(self._card)
        shadow.setBlurRadius(30)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(0, 0, 0, 100))
        self._card.setGraphicsEffect(shadow)
        root.addWidget(self._card)

        layout = QVBoxLayout(self._card)
        layout.setContentsMargins(20, 15, 20, 16)
        layout.setSpacing(9)

        # 顶部：品牌 + 实时时间
        header = QHBoxLayout()
        header.setSpacing(8)
        mark = QLabel(self._card)
        mark.setPixmap(make_brand_pixmap(30))
        mark.setFixedSize(30, 30)
        header.addWidget(mark)
        brand = QLabel("课程助手", self._card)
        brand.setObjectName("brandTitle")
        header.addWidget(brand)
        header.addStretch(1)
        clock_box = QVBoxLayout()
        clock_box.setSpacing(0)
        self._clock_label = QLabel("--:--", self._card)
        self._clock_label.setObjectName("clockLabel")
        self._clock_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._date_label = QLabel("", self._card)
        self._date_label.setObjectName("dateLabel")
        self._date_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        clock_box.addWidget(self._clock_label)
        clock_box.addWidget(self._date_label)
        header.addLayout(clock_box)
        layout.addLayout(header)

        # 跑操高亮横幅（默认隐藏）
        self._alert_banner = QFrame(self._card)
        self._alert_banner.setObjectName("alertBanner")
        alert_layout = QVBoxLayout(self._alert_banner)
        alert_layout.setContentsMargins(13, 9, 13, 10)
        alert_layout.setSpacing(2)
        self._alert_title = QLabel("跑操时间到", self._alert_banner)
        self._alert_title.setObjectName("alertTitle")
        self._alert_detail = QLabel("", self._alert_banner)
        self._alert_detail.setObjectName("alertDetail")
        self._alert_detail.setWordWrap(True)
        alert_layout.addWidget(self._alert_title)
        alert_layout.addWidget(self._alert_detail)
        self._alert_banner.setVisible(False)
        layout.addWidget(self._alert_banner)

        # 当前课程
        current_head = QHBoxLayout()
        current_label = QLabel("当前课程", self._card)
        current_label.setObjectName("sectionLabel")
        self._current_tag = QLabel("", self._card)
        self._current_tag.setObjectName("currentTag")
        self._current_tag.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        current_head.addWidget(current_label)
        current_head.addStretch(1)
        current_head.addWidget(self._current_tag)
        layout.addLayout(current_head)

        self._current_name = QLabel("暂无课程", self._card)
        self._current_name.setObjectName("currentName")
        self._current_name.setWordWrap(True)
        self._current_meta = QLabel("", self._card)
        self._current_meta.setObjectName("currentMeta")
        self._current_meta.setWordWrap(True)
        layout.addWidget(self._current_name)
        layout.addWidget(self._current_meta)

        divider = QFrame(self._card)
        divider.setObjectName("divider")
        divider.setFrameShape(QFrame.Shape.NoFrame)
        layout.addSpacing(1)
        layout.addWidget(divider)
        layout.addSpacing(1)

        # 下一节
        next_head = QHBoxLayout()
        next_label = QLabel("下一节", self._card)
        next_label.setObjectName("sectionLabel")
        self._next_tag = QLabel("", self._card)
        self._next_tag.setObjectName("nextTag")
        self._next_tag.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        next_head.addWidget(next_label)
        next_head.addStretch(1)
        next_head.addWidget(self._next_tag)
        layout.addLayout(next_head)

        self._next_name = QLabel("暂无课程", self._card)
        self._next_name.setObjectName("nextName")
        self._next_name.setWordWrap(True)
        self._next_meta = QLabel("", self._card)
        self._next_meta.setObjectName("nextMeta")
        self._next_meta.setWordWrap(True)
        layout.addWidget(self._next_name)
        layout.addWidget(self._next_meta)
        layout.addSpacing(2)

        # 倒计时区域
        box = QFrame(self._card)
        box.setObjectName("countdownBox")
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(13, 10, 13, 10)
        box_layout.setSpacing(8)

        exam_row = QHBoxLayout()
        exam_row.setSpacing(10)
        exam_badge = QLabel("考试", box)
        exam_badge.setObjectName("examBadge")
        exam_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        exam_badge.setFixedWidth(52)
        exam_text = QVBoxLayout()
        exam_text.setSpacing(1)
        self._exam_main = QLabel("暂无考试安排", box)
        self._exam_main.setObjectName("examMain")
        self._exam_main.setWordWrap(True)
        self._exam_detail = QLabel("", box)
        self._exam_detail.setObjectName("examDetail")
        self._exam_detail.setWordWrap(True)
        exam_text.addWidget(self._exam_main)
        exam_text.addWidget(self._exam_detail)
        exam_row.addWidget(exam_badge, 0, Qt.AlignmentFlag.AlignTop)
        exam_row.addLayout(exam_text, 1)
        box_layout.addLayout(exam_row)

        inner_divider = QFrame(box)
        inner_divider.setFixedHeight(1)
        inner_divider.setStyleSheet("background-color: rgba(255, 255, 255, 16); border: none;")
        box_layout.addWidget(inner_divider)

        gk_row = QHBoxLayout()
        gk_row.setSpacing(10)
        gk_badge = QLabel("高考", box)
        gk_badge.setObjectName("gaokaoBadge")
        gk_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        gk_badge.setFixedWidth(52)
        gk_text = QVBoxLayout()
        gk_text.setSpacing(1)
        self._gaokao_main = QLabel("", box)
        self._gaokao_main.setObjectName("gaokaoMain")
        self._gaokao_main.setWordWrap(True)
        self._gaokao_detail = QLabel("", box)
        self._gaokao_detail.setObjectName("gaokaoDetail")
        self._gaokao_detail.setWordWrap(True)
        gk_text.addWidget(self._gaokao_main)
        gk_text.addWidget(self._gaokao_detail)
        gk_row.addWidget(gk_badge, 0, Qt.AlignmentFlag.AlignTop)
        gk_row.addLayout(gk_text, 1)
        box_layout.addLayout(gk_row)
        layout.addWidget(box)

    # ------------------------------------------------------------------ 配置与数据
    def update_config(self, config: dict) -> None:
        """应用显示设置、课程、考试与高考结束日，并立即刷新显示。"""
        self._overlay_cfg = dict(config.get("overlay", {}))
        courses: list[Course] = []
        for item in config.get("courses", []):
            try:
                courses.append(Course.from_dict(item))
            except Exception as exc:  # noqa: BLE001
                LOG.warning("悬浮窗忽略无效课程：%s", exc)
        self._courses = courses
        exams: list[Exam] = []
        for item in config.get("exams", []):
            try:
                exams.append(Exam.from_dict(item))
            except Exception as exc:  # noqa: BLE001
                LOG.warning("悬浮窗忽略无效考试：%s", exc)
        self._exams = exams
        gaokao = config.get("gaokao", {})
        try:
            self._gaokao_end = (int(gaokao.get("end_month", 6)), int(gaokao.get("end_day", 10)))
        except (TypeError, ValueError):
            self._gaokao_end = (6, 10)

        font_size = int(self._overlay_cfg.get("font_size", 13))
        opacity = float(self._overlay_cfg.get("opacity", 0.90))
        self._card_width = max(360, int(388 + (font_size - 13) * 12))
        self._card.setFixedWidth(self._card_width)
        self._card.setStyleSheet(_build_overlay_qss(font_size, opacity))
        self.setFixedWidth(self._card_width + 28)
        self.refresh()
        self._layout_and_position()

    def _bind_screen_signals(self) -> None:
        app = QGuiApplication.instance()
        if app is None:
            return
        app.primaryScreenChanged.connect(self._on_primary_screen_changed)
        app.screenAdded.connect(self._bind_screen)
        self._bind_screen(app.primaryScreen())

    def _bind_screen(self, screen: QScreen | None) -> None:
        if screen is None:
            return
        if not any(screen == existing for existing in self._bound_screens):
            screen.availableGeometryChanged.connect(self._on_screen_geometry_changed)
            self._bound_screens.append(screen)

    def _on_primary_screen_changed(self, screen: QScreen | None) -> None:
        self._bind_screen(screen)
        self._layout_and_position()

    def _on_screen_geometry_changed(self, *_args) -> None:
        self._layout_and_position()

    # ------------------------------------------------------------------ 刷新逻辑
    def refresh(self, now: datetime | None = None) -> None:
        """按当前时间（或传入时间）刷新全部显示。控制器每分钟调用一次。"""
        moment = now or datetime.now()
        date_today = moment.date()

        self._clock_label.setText(moment.strftime("%H:%M"))
        self._date_label.setText(f"{moment.month}月{moment.day}日 {weekday_name(moment.isoweekday())}")

        status = get_course_status(moment, self._courses)
        if status.current is not None:
            course = status.current
            self._current_name.setText(course.name)
            self._current_meta.setText(f"第{course.period}节 · {course.start}–{course.end}")
            remaining = 1
            if status.current_end is not None:
                remaining = max(1, math.ceil((status.current_end - moment).total_seconds() / 60))
            self._current_tag.setText(f"进行中 · 剩余 {remaining} 分钟")
        else:
            self._current_name.setText("暂无课程")
            self._current_tag.setText("")
            self._current_meta.setText("当前时段没有课程" if self._courses else "尚未导入课表，可在设置中添加")
        if not self._courses:
            self._current_name.setText("暂无课程")

        if status.next_course is not None and status.next_start is not None and status.next_day_offset is not None:
            course = status.next_course
            offset = status.next_day_offset
            day_text = course_day_label(moment, offset)
            self._next_name.setText(course.name)
            self._next_meta.setText(f"{day_text} 第{course.period}节 · {course.start}–{course.end}")
            seconds = max(0.0, (status.next_start - moment).total_seconds())
            minutes = max(1, math.ceil(seconds / 60))
            if offset == 0:
                if minutes < 60:
                    self._next_tag.setText(f"还有 {minutes} 分钟")
                else:
                    hours, rest = divmod(minutes, 60)
                    self._next_tag.setText(f"还有 {hours} 小时" + (f" {rest} 分钟" if rest else ""))
            elif offset == 1:
                self._next_tag.setText("明天")
            else:
                self._next_tag.setText(f"{offset} 天后")
        else:
            self._next_name.setText("暂无课程")
            self._next_meta.setText("导入课表后会自动显示下一节课程" if not self._courses else "没有可显示的后续课程")
            self._next_tag.setText("")

        exam = exam_countdown(self._exams, date_today)
        self._exam_main.setText(exam.text)
        self._exam_detail.setText(exam.detail)

        gk = gaokao_countdown(date_today, *self._gaokao_end)
        self._gaokao_main.setText(gk.text)
        self._gaokao_detail.setText(gk.detail)

        current_text = self._current_name.text()
        self._last_tooltip = f"573Helper 课程助手\n当前：{current_text}\n{exam.text} · {gk.text}"
        if self.isVisible():
            self._layout_and_position()

    def tooltip_text(self) -> str:
        return self._last_tooltip

    # ------------------------------------------------------------------ 跑操提示
    def show_running_alert(self, title: str = "跑操时间到", detail: str = "", duration_ms: int = RUNNING_ALERT_MS) -> None:
        """高亮显示跑操横幅，默认 10 分钟后自动收起；多次触发会重置计时。"""
        self._alert_title.setText(title)
        self._alert_detail.setText(detail)
        self._alert_detail.setVisible(bool(detail))
        self._alert_banner.setVisible(True)
        self._alert_token += 1
        token = self._alert_token
        QTimer.singleShot(max(1000, int(duration_ms)), lambda t=token: self._hide_alert(t))
        self._layout_and_position()

    def hide_running_alert(self) -> None:
        self._alert_token += 1
        self._alert_banner.setVisible(False)
        self._layout_and_position()

    def _hide_alert(self, token: int) -> None:
        if token != self._alert_token:
            return
        self._alert_banner.setVisible(False)
        self._layout_and_position()

    @property
    def alert_visible(self) -> bool:
        # 用 isHidden() 而不是 isVisible()：悬浮窗被隐藏时（例如用户手动隐藏）
        # 横幅仍应保留"已展开"的状态，重新显示悬浮窗后继续可见。
        return not self._alert_banner.isHidden()

    # ------------------------------------------------------------------ 位置
    def _layout_and_position(self) -> None:
        self.layout().activate()
        self.adjustSize()
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        margin_top = int(self._overlay_cfg.get("margin_top", 18))
        margin_right = int(self._overlay_cfg.get("margin_right", 18))
        x = geo.x() + geo.width() - self.width() - margin_right
        y = geo.y() + margin_top
        x = max(geo.x(), x)
        y = max(geo.y(), y)
        self.move(int(x), int(y))

    def show_overlay(self) -> None:
        self._layout_and_position()
        self.show()
        QTimer.singleShot(0, self._after_show)

    def _after_show(self) -> None:
        self._layout_and_position()
        # Windows 下再次确认置顶且不激活（避免抢走讲台软件焦点）
        if sys.platform == "win32":
            try:
                hwnd = int(self.winId())
                user32 = ctypes.windll.user32
                HWND_TOPMOST = -1
                SWP_NOSIZE = 0x0001
                SWP_NOMOVE = 0x0002
                SWP_NOACTIVATE = 0x0010
                user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
            except Exception as exc:  # noqa: BLE001
                LOG.debug("确认悬浮窗置顶失败：%s", exc)

    def hide_overlay(self) -> None:
        self.hide()


__all__ = ["OverlayWindow", "RUNNING_ALERT_MS"]

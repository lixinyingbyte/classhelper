"""界面与运行时控制逻辑测试（离屏平台）：悬浮窗、设置窗口、U 盘导出、提醒与清理。"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from PySide6.QtCore import QDate, QTime, Qt
from PySide6.QtWidgets import QDialog, QMessageBox

from app.automation.photo_archive import UNMATCHED_COURSE
from app.automation.usb_monitor import UsbDrive
from app.config import default_config, normalize_config, save_config
from app.controller import AppController
from app.models import Course, PeriodTime
from app.task_scheduler import TaskSyncResult
from app.ui.overlay import OverlayWindow
from app.ui.settings_dialog import SettingsDialog
from app.ui.usb_export_dialog import USBExportDialog
from tests.conftest import wait_until


# ---------------------------------------------------------------------------
# 数据构造
# ---------------------------------------------------------------------------

@pytest.fixture
def full_config():
    cfg = default_config()
    cfg["courses"] = [
        Course(4, 3, "语文", "10:10", "10:55").to_dict(),   # 周四
        Course(4, 4, "数学", "11:05", "11:50").to_dict(),
        Course(1, 1, "英语", "08:00", "08:45").to_dict(),
    ]
    cfg["exams"] = [
        {"name": "期末考试", "date": "2027-01-18"},
        {"name": "期中考试", "date": "2027-04-15"},
    ]
    return normalize_config(cfg)


@pytest.fixture
def safe_config(tmp_path):
    """不注册任何关机任务、不启用跑操的测试配置。"""
    cfg = default_config()
    cfg["running"].update({"enabled": False, "sound": False, "shutdown": False})
    cfg["shutdown"].update({"enabled": False, "times": []})
    cfg["cleanup"].update({"enabled": False, "dry_run": True})
    cfg["archive"].update({
        "source_dir": str(tmp_path / "EasiCameraPhoto"),
        "archive_dir": str(tmp_path / "展板归档"),
        "watch_enabled": False,
        "dry_run": True,
    })
    cfg["overlay"]["visible"] = False
    return normalize_config(cfg)


# ---------------------------------------------------------------------------
# 悬浮窗
# ---------------------------------------------------------------------------

def test_overlay_window_flags_and_content(qapp, full_config):
    overlay = OverlayWindow(full_config)
    try:
        flags = overlay.windowFlags()
        assert flags & Qt.WindowType.Tool
        assert flags & Qt.WindowType.FramelessWindowHint
        assert flags & Qt.WindowType.WindowStaysOnTopHint
        assert flags & Qt.WindowType.WindowDoesNotAcceptFocus
        assert overlay.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        assert overlay.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        overlay.refresh(datetime(2026, 12, 31, 10, 20, 30))  # 周四第 3 节
        assert overlay._current_name.text() == "语文"
        assert overlay._current_meta.text() == "第3节 · 10:10–10:55"
        assert overlay._current_tag.text() == "进行中 · 剩余 35 分钟"
        assert overlay._next_name.text() == "数学"
        assert overlay._next_meta.text() == "今天 第4节 · 11:05–11:50"
        assert overlay._next_tag.text() == "还有 45 分钟"
        assert overlay._exam_main.text() == "距下一次普通考试还有 18 天"
        assert "期末考试" in overlay._exam_detail.text()
        assert overlay._gaokao_main.text() == "距高考还有 158 天"
        assert overlay._gaokao_detail.text() == "2027年高考 · 6月7日—6月10日"
        assert overlay._clock_label.text() == "10:20"
        assert "当前：语文" in overlay.tooltip_text()
    finally:
        overlay.deleteLater()


def test_overlay_today_no_exam_no_course_and_gaokao_states(qapp):
    cfg = normalize_config({
        "courses": [Course(1, 1, "英语", "08:00", "08:45").to_dict()],
        "exams": [{"name": "期中考试", "date": "2027-04-15"}],
    })
    overlay = OverlayWindow(cfg)
    try:
        # 2027-04-15 周四：今天考试，但没有课
        overlay.refresh(datetime(2027, 4, 15, 9, 0))
        assert overlay._exam_main.text() == "今天"
        assert "期中考试" in overlay._exam_detail.text()
        assert overlay._current_name.text() == "暂无课程"
        assert overlay._next_name.text() == "英语"
        assert overlay._next_meta.text() == "周一 第1节 · 08:00–08:45"
        # 2027-04-15 是周四，下一节课是下周一（4 月 19 日），间隔 4 天
        assert overlay._next_tag.text() == "4 天后"

        # 空课表 + 空考试
        empty = normalize_config({"courses": [], "exams": []})
        overlay.update_config(empty)
        overlay.refresh(datetime(2027, 4, 15, 9, 0))
        assert overlay._current_name.text() == "暂无课程"
        assert overlay._next_name.text() == "暂无课程"
        assert overlay._exam_main.text() == "暂无考试安排"

        # 高考进行中
        overlay.refresh(datetime(2027, 6, 8, 9, 0))
        assert overlay._gaokao_main.text() == "高考进行中"
        assert "2027年高考" in overlay._gaokao_detail.text()
        # 高考结束后进入下一年
        overlay.refresh(datetime(2027, 6, 11, 9, 0))
        assert overlay._gaokao_main.text().startswith("距高考还有 ")
        assert "2028年高考" in overlay._gaokao_detail.text()
    finally:
        overlay.deleteLater()


def test_overlay_settings_and_position(qapp, full_config):
    overlay = OverlayWindow(full_config)
    try:
        cfg = normalize_config(full_config)
        cfg["overlay"].update({"opacity": 0.5, "font_size": 18, "margin_top": 40, "margin_right": 30})
        overlay.update_config(cfg)
        assert "rgba(15, 23, 42, 128)" in overlay._card.styleSheet()
        assert "font-size: 26px" in overlay._card.styleSheet()  # 当前课程字号 = 18 + 8
        overlay.show_overlay()
        qapp.processEvents()
        geo = qapp.primaryScreen().availableGeometry()
        assert overlay.y() == geo.y() + 40
        assert overlay.x() + overlay.width() + 30 == geo.x() + geo.width()
        assert overlay.isVisible()
        overlay.hide_overlay()
        qapp.processEvents()
        assert not overlay.isVisible()
    finally:
        overlay.deleteLater()


def test_overlay_running_alert_highlight_and_auto_hide(qapp, full_config):
    overlay = OverlayWindow(full_config)
    try:
        overlay.refresh(datetime(2026, 12, 31, 10, 0))
        assert not overlay.alert_visible
        overlay.show_running_alert("跑操时间到", "请各班有序前往操场", duration_ms=250)
        assert overlay.alert_visible and overlay._alert_title.text() == "跑操时间到"
        assert wait_until(lambda: not overlay.alert_visible, 2.0)
    finally:
        overlay.deleteLater()


# ---------------------------------------------------------------------------
# 设置窗口
# ---------------------------------------------------------------------------

def _make_settings(qapp, tmp_path, monkeypatch):
    cfg = default_config()
    cfg["courses"] = []
    cfg["exams"] = [{"name": "很久以后", "date": "2099-01-01"}, {"name": "更久以后", "date": "2099-06-01"}]
    path = tmp_path / "config.json"
    save_config(cfg, path)
    dialog = SettingsDialog(cfg, path, task_status_text="关机任务已同步：10:00、12:00、21:00")
    return dialog, cfg, path


def test_settings_reload_filters_past_exams_and_populates(qapp, tmp_path, monkeypatch):
    cfg = default_config()
    cfg["courses"] = [Course(1, 1, "语文", "08:00", "08:45").to_dict()]
    cfg["exams"] = [
        {"name": "已过期", "date": "2000-01-01"},
        {"name": "很久以后", "date": "2099-01-01"},
    ]
    cfg = normalize_config(cfg)
    dialog = SettingsDialog(cfg, tmp_path / "config.json", task_status_text="关机任务已同步：10:00")
    try:
        assert dialog._period_table.rowCount() == 8
        assert dialog._course_table.rowCount() == 1
        assert dialog._course_table.item(0, 2).text() == "语文"
        assert dialog._exam_table.rowCount() == 1
        assert "2000-01-01" not in str(dialog._working["exams"])
        assert dialog._shutdown_rows_layout.count() == 2
        assert "10:00" in dialog._plan_preview.text() and "21:00" in dialog._plan_preview.text()
        assert "上次任务同步" in dialog._task_status_label.text()
        assert dialog._overlay_visible.isChecked()
        assert dialog._opacity_slider.value() == 90
        assert dialog._source_dir_edit.text() == ""
    finally:
        dialog.deleteLater()


def test_settings_manual_period_and_course_editing(qapp, tmp_path, monkeypatch):
    warnings: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: warnings.append(str(args[2] if len(args) > 2 else "")))
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    dialog, _cfg, _path = _make_settings(qapp, tmp_path, monkeypatch)
    try:
        # 添加节次 -> 第 9 节
        dialog._add_period()
        assert dialog._period_table.rowCount() == 9
        assert len(dialog._periods()) == 9
        assert dialog._course_period_combo.count() == 9
        p9 = dialog._periods()[-1]
        assert p9.period == 9 and p9.start == "17:40" and p9.end == "18:25"

        # 修改第 1 节结束时间，引用第 1 节的课程时间同步
        dialog._add_course_prefill = None
        dialog._course_weekday_combo.setCurrentIndex(0)  # 周一
        dialog._course_period_combo.setCurrentIndex(0)   # 第 1 节
        dialog._course_name_edit.setText("语文")
        dialog._add_course()
        assert dialog._course_table.rowCount() == 1
        assert dialog._working["courses"][0]["name"] == "语文"
        dialog._on_period_time_changed(1, "end", QTime(8, 50))
        assert dialog._periods()[0].end == "08:50"
        assert dialog._working["courses"][0]["end"] == "08:50"
        assert "08:50" in dialog._course_table.item(0, 4).text()

        # 非法时间：结束早于开始 -> 提示并保持原值
        dialog._on_period_time_changed(1, "start", QTime(9, 0))
        assert warnings and "结束时间必须晚于开始时间" in warnings[-1]
        assert dialog._periods()[0].start == "08:00"

        # 重复课程被拦截
        dialog._course_name_edit.setText("语文")
        dialog._add_course()
        assert dialog._course_table.rowCount() == 1

        # 空名称拦截
        dialog._course_name_edit.setText("   ")
        dialog._add_course()
        assert dialog._course_table.rowCount() == 1 and len(warnings) >= 2

        # 正在使用的节次无法删除
        dialog._delete_period(1)
        assert len(dialog._periods()) == 9
        # 未被使用的第 9 节可删除
        dialog._delete_period(9)
        assert len(dialog._periods()) == 8

        # 双击修改课程名（模拟 itemChanged）
        item = dialog._course_table.item(0, 2)
        item.setText("语文阅读")
        assert dialog._working["courses"][0]["name"] == "语文阅读"

        # 选中行删除
        dialog._course_table.selectRow(0)
        dialog._delete_selected_courses()
        assert dialog._working["courses"] == [] and dialog._course_table.rowCount() == 0
    finally:
        dialog.deleteLater()


def test_settings_exam_gaokao_and_plan_preview(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    dialog, _cfg, _path = _make_settings(qapp, tmp_path, monkeypatch)
    try:
        assert dialog._exam_table.rowCount() == 2
        dialog._exam_name_edit.setText("模拟考试")
        dialog._exam_date_edit.setDate(QDate(2099, 12, 31))
        dialog._add_exam()
        assert dialog._exam_table.rowCount() == 3
        assert dialog._working["exams"][-1] == {"name": "模拟考试", "date": "2099-12-31"}
        # 删除中间一场
        dialog._delete_exam(0)
        assert dialog._exam_table.rowCount() == 2

        # 高考结束日：6 月 5 日无效，6 月 10 日有效
        dialog._gaokao_month.setCurrentIndex(dialog._gaokao_month.findData(6))
        dialog._gaokao_day.setValue(5)
        assert dialog._gaokao_preview_main.text() == "结束日无效"
        dialog._gaokao_day.setValue(10)
        assert ("高考" in dialog._gaokao_preview_main.text())
        assert "6月7日—6月10日" in dialog._gaokao_preview_detail.text()

        # 关机计划预览随开关变化
        assert {"10:00", "12:00", "21:00"} <= {t for t in ("10:00", "12:00", "21:00") if t in dialog._plan_preview.text()}
        dialog._shutdown_enabled.setChecked(False)
        assert "10:00" in dialog._plan_preview.text() and "12:00" not in dialog._plan_preview.text()
        dialog._running_shutdown.setChecked(False)
        assert "无（不会注册任何关机任务）" in dialog._plan_preview.text()
        dialog._shutdown_enabled.setChecked(True)
        dialog._running_shutdown.setChecked(True)

        # 添加/移除定时关机时间
        dialog._shutdown_add_time.setTime(QTime(18, 0))
        dialog._add_shutdown_time()
        assert "18:00" in dialog._working["shutdown"]["times"]
        dialog._add_shutdown_time()  # 重复添加不生效
        assert dialog._working["shutdown"]["times"].count("18:00") == 1
        dialog._remove_shutdown_time("18:00")
        assert "18:00" not in dialog._working["shutdown"]["times"]

        # 清理模式切换：启动时执行时禁用时间输入
        dialog._cleanup_mode.setCurrentIndex(dialog._cleanup_mode.findData("startup"))
        assert not dialog._cleanup_time.isEnabled()
        dialog._cleanup_mode.setCurrentIndex(dialog._cleanup_mode.findData("daily"))
        assert dialog._cleanup_time.isEnabled()
    finally:
        dialog.deleteLater()


def test_settings_archive_validation_and_save(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    dialog, _cfg, _path = _make_settings(qapp, tmp_path, monkeypatch)
    saved: list[dict] = []
    dialog.settings_saved.connect(saved.append)
    try:
        source = tmp_path / "EasiCameraPhoto"
        source.mkdir()
        nested = source / "归档"
        assert dialog._validate_archive_paths(source, nested) is not None
        assert dialog._validate_archive_paths(source, source) is not None
        outside = tmp_path / "归档"
        assert dialog._validate_archive_paths(source, outside) is None

        # 目录状态提示
        dialog._source_dir_edit.setText(str(source))
        assert dialog._weixiao_status_label.objectName() == "statusOk"
        dialog._source_dir_edit.setText(str(tmp_path / "missing"))
        assert dialog._weixiao_status_label.objectName() == "statusWarn"
        dialog._source_dir_edit.setText(str(source))
        dialog._archive_dir_edit.setText(str(outside))

        # 修改悬浮窗设置并保存
        dialog._opacity_slider.setValue(75)
        dialog._font_size_spin.setValue(16)
        dialog._margin_top_spin.setValue(30)
        dialog._margin_right_spin.setValue(24)
        dialog._archive_dry_run.setChecked(False)
        dialog._cleanup_enabled.setChecked(True)
        dialog._cleanup_days.setValue(45)
        dialog._cleanup_dry_run.setChecked(False)
        dialog._gaokao_day.setValue(9)
        dialog._on_save()
        assert len(saved) == 1
        out = saved[0]
        assert out["overlay"]["opacity"] == 0.75 and out["overlay"]["font_size"] == 16
        assert out["overlay"]["margin_top"] == 30 and out["overlay"]["margin_right"] == 24
        assert out["archive"]["source_dir"] == str(source) and out["archive"]["archive_dir"] == str(outside)
        assert out["archive"]["dry_run"] is False
        assert out["cleanup"]["enabled"] is True and out["cleanup"]["days"] == 45 and out["cleanup"]["dry_run"] is False
        assert out["gaokao"] == {"end_month": 6, "end_day": 9}
        assert not dialog.isVisible()
    finally:
        dialog.deleteLater()


def test_settings_save_blocked_when_archive_inside_source(qapp, tmp_path, monkeypatch):
    warnings: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: warnings.append(str(args[2])))
    dialog, _cfg, _path = _make_settings(qapp, tmp_path, monkeypatch)
    saved: list[dict] = []
    dialog.settings_saved.connect(saved.append)
    try:
        dialog.show()
        qapp.processEvents()
        source = tmp_path / "EasiCameraPhoto"
        source.mkdir()
        dialog._source_dir_edit.setText(str(source))
        dialog._archive_dir_edit.setText(str(source / "inside"))
        dialog._on_save()
        assert saved == [] and warnings
        assert "不能位于展台照片目录内部" in warnings[-1]
        assert dialog.isVisible()
    finally:
        dialog.deleteLater()


def test_settings_cancel_and_close_to_tray(qapp, tmp_path, monkeypatch):
    dialog, _cfg, _path = _make_settings(qapp, tmp_path, monkeypatch)
    saved: list[dict] = []
    hidden: list[bool] = []
    dialog.settings_saved.connect(saved.append)
    dialog.hidden_to_tray.connect(lambda: hidden.append(True))
    try:
        dialog.show()
        qapp.processEvents()
        dialog._opacity_slider.setValue(60)
        dialog._on_cancel()
        assert saved == [] and not dialog.isVisible()
        assert dialog._working["overlay"]["opacity"] == 0.90  # 取消不修改原配置

        dialog.show()
        qapp.processEvents()
        dialog.close()  # 关闭主窗口 -> 最小化到托盘
        qapp.processEvents()
        assert hidden == [True] and not dialog.isVisible()
    finally:
        dialog.deleteLater()


def test_settings_scan_and_cleanup_dry_run(qapp, tmp_path, monkeypatch):
    captured: list[tuple[str, str]] = []

    class FakeResultDialog:
        def __init__(self, title, summary, lines, note="", parent=None):
            captured.append((title, summary))

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr("app.ui.settings_dialog.ResultListDialog", FakeResultDialog)
    dialog, _cfg, _path = _make_settings(qapp, tmp_path, monkeypatch)
    try:
        source = tmp_path / "EasiCameraPhoto"
        source.mkdir()
        old_photo = source / "20261201100000.jpg"
        old_photo.write_bytes(b"old")
        recent_photo = source / "20261230200000.jpg"
        recent_photo.write_bytes(b"recent")
        # 40 天前的周四 10:10 起是课程（配置中无课程 -> 未匹配课程）；这里只验证 dry-run
        stamp = (datetime.now() - timedelta(days=40)).timestamp()
        os.utime(old_photo, (stamp, stamp))
        dialog._source_dir_edit.setText(str(source))
        dialog._archive_dir_edit.setText(str(tmp_path / "归档"))
        dialog._archive_dry_run.setChecked(True)
        dialog._run_archive_scan_now()
        assert captured and "试运行" in captured[-1][1]
        assert old_photo.exists() and recent_photo.exists()  # 未移动
        assert not (tmp_path / "归档").exists()

        dialog._cleanup_days.setValue(30)
        dialog._cleanup_dry_run.setChecked(True)
        dialog._run_cleanup_now()
        assert captured and "试运行" in captured[-1][1] and "命中待清理 1 个" in captured[-1][1]
        assert old_photo.exists() and recent_photo.exists()  # dry-run 未删除
    finally:
        dialog.deleteLater()


# ---------------------------------------------------------------------------
# U 盘导出弹窗
# ---------------------------------------------------------------------------

def test_usb_export_dialog_export(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    archive_root = tmp_path / "展台归档"
    day_dir = archive_root / "2027-01-07" / "物理"
    day_dir.mkdir(parents=True)
    (day_dir / "a.jpg").write_bytes(b"AAA")
    (day_dir / "b.jpg").write_bytes(b"BBB")
    archive_root.joinpath("2027-01-07", UNMATCHED_COURSE).mkdir()
    archive_root.joinpath("2027-01-07", UNMATCHED_COURSE, "x.jpg").write_bytes(b"X")
    usb = tmp_path / "USB"
    usb.mkdir()
    courses = [Course(4, 3, "物理", "10:10", "10:55"), Course(4, 1, "语文", "08:00", "08:45")]
    dialog = USBExportDialog(archive_root, courses, [UsbDrive(str(usb), "课堂U盘")], default_drive_root=str(usb))
    try:
        dialog._date_edit.setDate(QDate(2027, 1, 7))  # 周四
        qapp.processEvents()
        labels = [dialog._course_combo.itemText(i) for i in range(dialog._course_combo.count())]
        assert any("第3节 · 物理" in label for label in labels)
        assert any("未匹配课程" in label for label in labels)
        # 默认优先选中确实有照片的课程（物理）
        assert dialog._course_combo.currentData() == "物理"
        assert dialog._photo_list.count() == 2
        assert dialog._export_button.isEnabled()
        assert "573Helper导出" in dialog._dest_label.text()

        dialog._on_export()
        dest = usb / "573Helper导出" / "2027-01-07" / "物理"
        assert sorted(p.name for p in dest.iterdir()) == ["a.jpg", "b.jpg"]
        assert dialog.result() == QDialog.DialogCode.Accepted

        # 没有归档照片的日期：导出按钮禁用并给出提示
        no_photo = USBExportDialog(archive_root, courses, [UsbDrive(str(usb), "课堂U盘")])
        no_photo._date_edit.setDate(QDate(2027, 1, 8))
        qapp.processEvents()
        assert not no_photo._export_button.isEnabled()
        assert "暂无归档照片" in no_photo._status_label.text()
        no_photo.deleteLater()
    finally:
        dialog.deleteLater()


# ---------------------------------------------------------------------------
# 控制器逻辑（不启动完整托盘循环）
# ---------------------------------------------------------------------------

def _make_controller(qapp, tmp_path, cfg):
    path = tmp_path / "config.json"
    save_config(cfg, path)
    controller = AppController(qapp, cfg, path)
    controller.overlay.hide_overlay()
    return controller


def test_controller_running_reminder_once_per_day(qapp, tmp_path, safe_config, monkeypatch):
    cfg = safe_config
    cfg["running"].update({"enabled": True, "time": "10:00", "sound": False, "shutdown": False})
    cfg["shutdown"]["enabled"] = False
    controller = _make_controller(qapp, tmp_path, cfg)
    try:
        controller._last_task_result = TaskSyncResult(desired_plan={}, ensured=[], removed=[], failed=[])
        assert controller._check_running_reminder(datetime(2026, 12, 31, 9, 59)) is False
        assert controller._check_running_reminder(datetime(2026, 12, 31, 10, 0, 3)) is True
        assert controller.config["running"]["last_reminded_date"] == "2026-12-31"
        assert controller.overlay.alert_visible
        assert "本次不会自动关机" in controller.overlay._alert_detail.text()
        # 同一天同一分钟/再次调用都不重复
        assert controller._check_running_reminder(datetime(2026, 12, 31, 10, 0, 30)) is False
        assert controller._check_running_reminder(datetime(2026, 12, 31, 10, 1, 0)) is False
        # 去重日期已持久化
        assert '"last_reminded_date": "2026-12-31"' in (tmp_path / "config.json").read_text(encoding="utf-8")
        # 第二天再次提醒
        assert controller._check_running_reminder(datetime(2027, 1, 1, 10, 0, 0)) is True
        assert controller.config["running"]["last_reminded_date"] == "2027-01-01"
    finally:
        controller.overlay.deleteLater()
        controller.deleteLater()


def test_controller_running_reminder_mentions_shutdown_when_registered(qapp, tmp_path, safe_config):
    cfg = safe_config
    cfg["running"].update({"enabled": True, "time": "10:00", "sound": False, "shutdown": True})
    controller = _make_controller(qapp, tmp_path, cfg)
    try:
        controller._last_task_result = TaskSyncResult(
            desired_plan={"10:00": "跑操提醒后关机"}, ensured=["10:00"], removed=[], failed=[],
        )
        assert controller._check_running_reminder(datetime(2026, 12, 31, 10, 0, 0)) is True
        detail = controller.overlay._alert_detail.text()
        assert "60 秒后自动关机" in detail and "shutdown /a" in detail
    finally:
        controller.overlay.deleteLater()
        controller.deleteLater()


def test_controller_cleanup_schedule_dry_run_and_real(qapp, tmp_path, safe_config):
    cfg = safe_config
    source = tmp_path / "EasiCameraPhoto"
    source.mkdir()
    old = source / "old.jpg"
    old.write_bytes(b"x")
    stamp = (datetime(2026, 12, 31, 12, 0) - timedelta(days=40)).timestamp()
    os.utime(old, (stamp, stamp))
    cfg["archive"]["source_dir"] = str(source)
    cfg["cleanup"].update({"enabled": True, "mode": "daily", "time": "22:30", "days": 30, "dry_run": True})
    controller = _make_controller(qapp, tmp_path, cfg)
    try:
        now = datetime(2026, 12, 31, 22, 30, 1)
        assert controller._check_cleanup_schedule(datetime(2026, 12, 31, 22, 29)) is False
        assert controller._check_cleanup_schedule(now) is True
        assert old.exists()  # dry-run 不删除
        assert controller.config["cleanup"]["last_run_date"] == "2026-12-31"
        assert controller._check_cleanup_schedule(now) is False  # 同一天不重复

        # 开启真实清理 + 第二天
        controller.config["cleanup"]["dry_run"] = False
        assert controller._check_cleanup_schedule(datetime(2027, 1, 1, 22, 30, 0)) is True
        assert not old.exists()
    finally:
        controller.overlay.deleteLater()
        controller.deleteLater()


def test_controller_new_photo_dry_run_and_real(qapp, tmp_path, safe_config):
    cfg = safe_config
    source = tmp_path / "EasiCameraPhoto"
    source.mkdir()
    archive_root = tmp_path / "展台归档"
    cfg["archive"].update({"source_dir": str(source), "archive_dir": str(archive_root), "dry_run": True})
    cfg["courses"] = [Course(4, 3, "物理", "10:10", "10:55").to_dict()]
    controller = _make_controller(qapp, tmp_path, cfg)
    controller._monitor_dir = source
    try:
        photo = source / "20270107_103000.jpg"  # 周四 10:30 -> 物理
        photo.write_bytes(b"photo")
        controller._on_new_photo(str(photo))
        assert photo.exists() and not archive_root.exists()  # dry-run

        controller.config["archive"]["dry_run"] = False
        controller._on_new_photo(str(photo))
        target = archive_root / "2027-01-07" / "物理" / "20270107_103000.jpg"
        assert not photo.exists() and target.read_bytes() == b"photo"
    finally:
        controller.overlay.deleteLater()
        controller.deleteLater()

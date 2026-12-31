"""U 盘插入后的导出弹窗：选择归档日期与课程（节次），把对应照片复制到 U 盘。

目标路径：``<U盘>/573Helper导出/YYYY-MM-DD/<课程名>/<文件名>``，同名文件自动追加序号，不覆盖。
"""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path
from typing import Sequence

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from ..automation.photo_archive import (
    EXPORT_FOLDER_NAME,
    UNMATCHED_COURSE,
    available_archive_courses,
    export_archive_to_usb,
    list_archive_photos,
    sanitize_folder_name,
)
from ..automation.usb_monitor import UsbDrive
from ..models import Course
from ..schedule import courses_on_weekday
from .common import make_button

LOG = logging.getLogger("helper573.usb_export")


def _format_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size / 1024 / 1024:.1f} MB"


class USBExportDialog(QDialog):
    def __init__(
        self,
        archive_root: str | Path,
        courses: Sequence[Course],
        drives: Sequence[UsbDrive],
        default_drive_root: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("导出展台照片到 U 盘")
        self.setModal(True)
        self.resize(640, 580)
        self.setMinimumSize(560, 500)

        self._archive_root = Path(archive_root)
        self._courses = list(courses)
        self._drives = list(drives)
        self._filling = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)

        title = QLabel("导出展台照片到 U 盘", self)
        title.setStyleSheet("font-size: 19px; font-weight: 700; color: #0F172A;")
        layout.addWidget(title)
        desc = QLabel(
            "选择哪一天的哪一节课，把该课程归档文件夹中的照片复制到 U 盘。"
            "导出只复制文件，不会删除电脑中的归档原图。",
            self,
        )
        desc.setObjectName("cardDesc")
        desc.setWordWrap(True)
        layout.addWidget(desc)

        form_frame = QFrame(self)
        form_frame.setObjectName("card")
        form = QGridLayout(form_frame)
        form.setContentsMargins(16, 14, 16, 14)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(10)
        form.setColumnStretch(1, 1)

        drive_label = QLabel("目标 U 盘", form_frame)
        drive_label.setObjectName("fieldLabel")
        self._drive_combo = QComboBox(form_frame)
        for drive in self._drives:
            self._drive_combo.addItem(drive.display, drive.root)
        if self._drives and default_drive_root:
            index = self._drive_combo.findData(default_drive_root)
            if index >= 0:
                self._drive_combo.setCurrentIndex(index)
        if not self._drives:
            self._drive_combo.addItem("未检测到可移动磁盘", "")
            self._drive_combo.setEnabled(False)
        self._drive_combo.currentIndexChanged.connect(lambda _index: self._refresh_photos())
        form.addWidget(drive_label, 0, 0)
        form.addWidget(self._drive_combo, 0, 1, 1, 2)

        date_label = QLabel("归档日期", form_frame)
        date_label.setObjectName("fieldLabel")
        self._date_edit = QDateEdit(form_frame)
        self._date_edit.setCalendarPopup(True)
        self._date_edit.setDisplayFormat("yyyy-MM-dd")
        self._date_edit.setDate(QDate.currentDate())
        self._date_edit.dateChanged.connect(lambda _date: self._refresh_courses())
        form.addWidget(date_label, 1, 0)
        form.addWidget(self._date_edit, 1, 1)
        date_hint = QLabel("默认今天，可改为之前的任意日期", form_frame)
        date_hint.setObjectName("mutedLabel")
        form.addWidget(date_hint, 1, 2)

        course_label = QLabel("课程 / 节次", form_frame)
        course_label.setObjectName("fieldLabel")
        self._course_combo = QComboBox(form_frame)
        self._course_combo.setMinimumWidth(300)
        self._course_combo.currentIndexChanged.connect(lambda _index: self._refresh_photos())
        form.addWidget(course_label, 2, 0)
        form.addWidget(self._course_combo, 2, 1, 1, 2)
        layout.addWidget(form_frame)

        self._status_label = QLabel("", self)
        self._status_label.setObjectName("statusInfo")
        self._status_label.setWordWrap(True)
        layout.addWidget(self._status_label)

        self._photo_list = QListWidget(self)
        self._photo_list.setMinimumHeight(150)
        layout.addWidget(self._photo_list, 1)

        self._dest_label = QLabel("", self)
        self._dest_label.setObjectName("mutedLabel")
        self._dest_label.setWordWrap(True)
        layout.addWidget(self._dest_label)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        cancel_button = make_button("取消", parent=self)
        cancel_button.clicked.connect(self.reject)
        self._export_button = make_button("导出到 U 盘", "primary", parent=self)
        self._export_button.clicked.connect(lambda checked=False: self._on_export())
        bottom.addWidget(cancel_button)
        bottom.addWidget(self._export_button)
        layout.addLayout(bottom)

        self._refresh_courses()

    # ------------------------------------------------------------------ 数据刷新
    def _selected_date(self) -> date:
        qdate = self._date_edit.date()
        return date(qdate.year(), qdate.month(), qdate.day())

    def _drive_root(self) -> str:
        return str(self._drive_combo.currentData() or "")

    def _refresh_courses(self) -> None:
        if self._filling:
            return
        self._filling = True
        try:
            day = self._selected_date()
            options: list[tuple[str, str]] = []  # (folder_name, label)
            seen: set[str] = set()
            for course in courses_on_weekday(self._courses, day.isoweekday()):
                folder = sanitize_folder_name(course.name)
                if folder in seen:
                    continue
                seen.add(folder)
                options.append((folder, f"第{course.period}节 · {course.name}（{course.start}–{course.end}）"))
            for folder in available_archive_courses(self._archive_root, day):
                if folder in seen:
                    continue
                seen.add(folder)
                label = "未匹配课程（兜底归档）" if folder == UNMATCHED_COURSE else f"{folder}（归档目录中已有）"
                options.append((folder, label))
            self._course_combo.blockSignals(True)
            self._course_combo.clear()
            for folder, label in options:
                self._course_combo.addItem(label, folder)
            # 优先选中确实有照片的课程
            preferred = 0
            for index, (folder, _label) in enumerate(options):
                if list_archive_photos(self._archive_root, day, folder):
                    preferred = index
                    break
            if options:
                self._course_combo.setCurrentIndex(preferred)
            else:
                self._course_combo.addItem("该日期暂无课程与归档记录", "")
            self._course_combo.blockSignals(False)
        finally:
            self._filling = False
        self._refresh_photos()

    def _refresh_photos(self) -> None:
        if self._filling:
            return
        day = self._selected_date()
        folder = str(self._course_combo.currentData() or "")
        photos = list_archive_photos(self._archive_root, day, folder) if folder else []
        self._photo_list.clear()
        for photo in photos:
            try:
                size_text = _format_size(photo.stat().st_size)
            except OSError:
                size_text = "大小未知"
            self._photo_list.addItem(f"{photo.name}    {size_text}")
            item = self._photo_list.item(self._photo_list.count() - 1)
            item.setToolTip(str(photo))

        if photos:
            self._status_label.setObjectName("statusOk")
            self._status_label.setText(f"找到 {len(photos)} 张已归档照片：{day.isoformat()} / {folder}")
        else:
            self._status_label.setObjectName("statusWarn")
            self._status_label.setText(f"该日期与课程下暂无归档照片：{day.isoformat()} / {folder or '未选择课程'}")
        style = self._status_label.style()
        if style is not None:
            style.unpolish(self._status_label)
            style.polish(self._status_label)

        drive_root = self._drive_root()
        if drive_root and folder:
            dest = Path(drive_root) / EXPORT_FOLDER_NAME / day.isoformat() / folder
            self._dest_label.setText(f"导出位置：{dest}")
        else:
            self._dest_label.setText("导出位置：请插入 U 盘并选择课程")
        self._export_button.setEnabled(bool(drive_root and photos))

    # ------------------------------------------------------------------ 导出
    def _on_export(self) -> None:
        drive_root = self._drive_root()
        if not drive_root:
            QMessageBox.warning(self, "未检测到 U 盘", "当前没有可用的可移动磁盘，请插入 U 盘后重试。")
            return
        day = self._selected_date()
        folder = str(self._course_combo.currentData() or "")
        photos = list_archive_photos(self._archive_root, day, folder) if folder else []
        if not photos:
            QMessageBox.information(self, "没有可导出的照片", "当前选择的日期与课程下没有归档照片。")
            return
        try:
            result = export_archive_to_usb(self._archive_root, drive_root, day, folder)
        except (FileNotFoundError, OSError) as exc:
            LOG.error("导出展台照片到 U 盘失败：%s", exc)
            QMessageBox.warning(self, "导出失败", f"无法导出照片：\n{exc}\n\n请确认 U 盘仍然连接且可以写入。")
            return
        except Exception as exc:  # noqa: BLE001
            LOG.exception("导出展台照片到 U 盘出现未预期错误")
            QMessageBox.critical(self, "导出失败", f"导出时发生未预期错误：{exc}")
            return

        if result.failed:
            box = QMessageBox(self)
            box.setWindowTitle("导出完成（部分失败）")
            box.setIcon(QMessageBox.Icon.Warning)
            box.setText(f"已成功导出 {len(result.copied)} 张，失败 {len(result.failed)} 张。\n目标目录：{result.dest_dir}")
            box.setDetailedText("\n".join(f"{name}：{reason}" for name, reason in result.failed))
            box.exec()
            if result.copied:
                self.accept()
            return
        LOG.info("U 盘导出完成：%d 张 -> %s", len(result.copied), result.dest_dir)
        QMessageBox.information(
            self, "导出完成",
            f"已导出 {len(result.copied)} 张照片到：\n{result.dest_dir}",
        )
        self.accept()


__all__ = ["USBExportDialog"]

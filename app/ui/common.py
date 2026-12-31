"""通用界面小工具：按钮角色、结果清单弹窗、清理报告格式化。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..automation.cache_cleaner import CleanupResult


def make_button(text: str, role: str | None = None, tooltip: str | None = None, parent: QWidget | None = None) -> QPushButton:
    """创建带角色属性的按钮；角色样式由全局 QSS 的 ``QPushButton[role=...]`` 提供。"""
    button = QPushButton(text, parent)
    if role:
        button.setProperty("role", role)
    if tooltip:
        button.setToolTip(tooltip)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    return button


def format_cleanup_report(result: CleanupResult) -> tuple[str, list[str], str]:
    """返回（摘要, 清单行, 补充说明），用于结果弹窗与日志。"""
    lines: list[str] = []
    if result.dry_run:
        lines.append(f"目录：{result.root}")
        lines.append(f"过期阈值：修改时间早于 {result.cutoff:%Y-%m-%d %H:%M:%S}（保留 {result.days} 天）")
        if result.candidates:
            lines.append("")
            lines.append(f"待删除清单（共 {len(result.candidates)} 个，dry-run 不会删除）：")
            lines.extend(str(path) for path in result.candidates)
        else:
            lines.append("")
            lines.append("没有需要清理的图片。")
    else:
        lines.append(f"目录：{result.root}")
        if result.deleted:
            lines.append("")
            lines.append(f"已删除（{len(result.deleted)} 个）：")
            lines.extend(str(path) for path in result.deleted)
        if result.failed:
            lines.append("")
            lines.append(f"失败（{len(result.failed)} 个，已继续处理其他文件）：")
            lines.extend(f"{path} —— {reason}" for path, reason in result.failed)
        if not result.deleted and not result.failed:
            lines.append("没有需要清理的图片。")
    note_parts = [
        f"非图片跳过 {result.skipped_non_image} 个",
        f"未超过保留期 {result.skipped_not_old} 个",
        f"最近 {result.min_age_minutes} 分钟内修改而跳过 {result.skipped_recent} 个",
    ]
    if result.walk_errors:
        lines.append("")
        lines.append("目录遍历警告：")
        lines.extend(result.walk_errors)
    return result.summary(), lines, "；".join(note_parts) + "。"


class ResultListDialog(QDialog):
    """显示清理/扫描结果：顶部摘要 + 等宽字体清单。"""

    def __init__(
        self,
        title: str,
        summary: str,
        lines: list[str],
        note: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.resize(720, 480)
        self.setMinimumSize(560, 360)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)

        title_label = QLabel(title, self)
        title_label.setStyleSheet("font-size: 17px; font-weight: 700; color: #0F172A;")
        layout.addWidget(title_label)

        summary_label = QLabel(summary, self)
        summary_label.setObjectName("statusInfo")
        summary_label.setWordWrap(True)
        layout.addWidget(summary_label)

        editor = QPlainTextEdit(self)
        editor.setReadOnly(True)
        editor.setPlainText("\n".join(lines) if lines else "（无内容）")
        editor.setStyleSheet(
            "QPlainTextEdit { background:#FFFFFF; border:1px solid #E5E9F2; border-radius:10px; "
            "padding:8px; color:#334155; font-family:'Consolas','Microsoft YaHei UI',monospace; font-size:12px; }"
        )
        layout.addWidget(editor, 1)

        if note:
            note_label = QLabel(note, self)
            note_label.setObjectName("mutedLabel")
            note_label.setWordWrap(True)
            layout.addWidget(note_label)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        close_button = make_button("关闭", "primary", parent=self)
        close_button.clicked.connect(self.accept)
        bottom.addWidget(close_button)
        layout.addLayout(bottom)


def confirm_dialog(
    parent: QWidget | None,
    title: str,
    text: str,
    confirm_text: str = "确定",
    cancel_text: str = "取消",
    danger: bool = False,
    icon: str = "question",
) -> bool:
    """中文按钮的确认框，返回用户是否确认。"""
    from PySide6.QtWidgets import QMessageBox

    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    box.setIcon(
        QMessageBox.Icon.Warning if danger or icon == "warning"
        else QMessageBox.Icon.Question if icon == "question"
        else QMessageBox.Icon.Information
    )
    confirm_button = box.addButton(confirm_text, QMessageBox.ButtonRole.AcceptRole)
    cancel_button = box.addButton(cancel_text, QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel_button if danger else confirm_button)
    box.setEscapeButton(cancel_button)
    box.exec()
    return box.clickedButton() is confirm_button


def elide_middle(text: str, max_chars: int = 64) -> str:
    if len(text) <= max_chars:
        return text
    keep = max_chars - 3
    left = keep // 2
    right = keep - left
    return text[:left] + "..." + text[-right:]


__all__ = ["ResultListDialog", "confirm_dialog", "elide_middle", "format_cleanup_report", "make_button"]

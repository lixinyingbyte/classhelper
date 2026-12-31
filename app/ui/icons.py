"""界面图标：运行时用 QPainter 生成，不依赖外部图片资源。"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPixmap


def make_app_pixmap(size: int = 256) -> QPixmap:
    """蓝色渐变圆角方块 + 白色数字 5 + 琥珀色状态点。"""
    size = max(16, int(size))
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    margin = size * 0.06
    rect = QRectF(margin, margin, size - 2 * margin, size - 2 * margin)
    radius = size * 0.23
    gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
    gradient.setColorAt(0.0, QColor("#3B82F6"))
    gradient.setColorAt(0.55, QColor("#2563EB"))
    gradient.setColorAt(1.0, QColor("#1E3A8A"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(gradient)
    painter.drawRoundedRect(rect, radius, radius)

    # 高光
    highlight = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    highlight.setColorAt(0.0, QColor(255, 255, 255, 46))
    highlight.setColorAt(0.5, QColor(255, 255, 255, 0))
    painter.setBrush(highlight)
    painter.drawRoundedRect(rect, radius, radius)

    # 数字 5
    font = QFont("Segoe UI", 10)
    font.setBold(True)
    font.setPixelSize(int(size * 0.60))
    painter.setFont(font)
    painter.setPen(QColor("#FFFFFF"))
    text_rect = QRectF(0, -size * 0.015, size, size)
    painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignCenter), "5")

    # 右上角状态点
    dot_radius = size * 0.075
    dot_center_x = size - margin - dot_radius - size * 0.045
    dot_center_y = margin + dot_radius + size * 0.045
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#FBBF24"))
    painter.drawEllipse(QRectF(dot_center_x - dot_radius, dot_center_y - dot_radius,
                               dot_radius * 2, dot_radius * 2))
    painter.end()
    return pixmap


def make_app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(make_app_pixmap(size))
    return icon


def make_brand_pixmap(size: int = 64) -> QPixmap:
    return make_app_pixmap(size)

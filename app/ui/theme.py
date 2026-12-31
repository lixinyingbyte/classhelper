"""界面主题与全局样式表（浅色卡片风格，适配高 DPI）。"""

from __future__ import annotations

APP_STYLESHEET = r"""
* {
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", sans-serif;
    outline: none;
}
QWidget {
    color: #1F2937;
    font-size: 13px;
}
QDialog, QMessageBox {
    background-color: #F3F5FA;
}
QMessageBox QLabel {
    color: #1F2937;
    font-size: 13px;
}
QToolTip {
    background-color: #0F172A;
    color: #F8FAFC;
    border: none;
    padding: 6px 8px;
    border-radius: 6px;
    font-size: 12px;
}

/* ---------- 设置窗口 ---------- */
QDialog#settingsDialog {
    background-color: #F3F5FA;
}
QLabel#appTitle {
    font-size: 24px;
    font-weight: 700;
    color: #0F172A;
}
QLabel#appSubtitle {
    font-size: 13px;
    color: #64748B;
}
QLabel#configHint {
    font-size: 11px;
    color: #94A3B8;
}
QLabel#navSectionLabel {
    font-size: 11px;
    color: #94A3B8;
    font-weight: 600;
    padding: 4px 12px;
}
QFrame#sidebar {
    background-color: #FFFFFF;
    border: 1px solid #E5E9F2;
    border-radius: 16px;
}
QPushButton#navButton {
    text-align: left;
    border: none;
    background: transparent;
    border-radius: 10px;
    padding: 11px 14px;
    color: #4B5563;
    font-size: 14px;
    font-weight: 500;
    min-height: 20px;
}
QPushButton#navButton:hover {
    background-color: #F1F5FB;
    color: #1F2937;
}
QPushButton#navButton:checked {
    background-color: #E8EFFE;
    color: #1D4ED8;
    font-weight: 700;
}
QLabel#versionLabel {
    color: #94A3B8;
    font-size: 11px;
    padding: 6px 12px;
}
QScrollArea, QScrollArea > QWidget > QWidget {
    background: transparent;
    border: none;
}
QFrame#card {
    background-color: #FFFFFF;
    border: 1px solid #E5E9F2;
    border-radius: 14px;
}
QLabel#cardTitle {
    font-size: 16px;
    font-weight: 700;
    color: #0F172A;
}
QLabel#cardDesc, QLabel#hintLabel, QLabel#mutedLabel {
    font-size: 12px;
    color: #64748B;
    line-height: 150%;
}
QLabel#fieldLabel {
    font-size: 13px;
    font-weight: 600;
    color: #334155;
}
QLabel#statusOk {
    color: #047857;
    background-color: #ECFDF5;
    border: 1px solid #A7F3D0;
    border-radius: 8px;
    padding: 7px 10px;
    font-size: 12px;
}
QLabel#statusWarn {
    color: #92400E;
    background-color: #FFFBEB;
    border: 1px solid #FDE68A;
    border-radius: 8px;
    padding: 7px 10px;
    font-size: 12px;
}
QLabel#statusInfo {
    color: #1E40AF;
    background-color: #EFF6FF;
    border: 1px solid #BFDBFE;
    border-radius: 8px;
    padding: 7px 10px;
    font-size: 12px;
}
QLabel#statusPlain {
    color: #475569;
    font-size: 12px;
}
QLabel#planPreview {
    color: #1E3A8A;
    background-color: #EFF6FF;
    border: 1px solid #BFDBFE;
    border-radius: 10px;
    padding: 10px 12px;
    font-size: 13px;
    font-weight: 600;
}
QLabel#bigNumber {
    font-size: 34px;
    font-weight: 700;
    color: #1D4ED8;
}
QFrame#inlineHint {
    background-color: #F8FAFC;
    border: 1px solid #E5E9F2;
    border-radius: 10px;
}
QLabel#inlineHintText {
    color: #64748B;
    font-size: 12px;
}

/* ---------- 按钮 ---------- */
QPushButton {
    background-color: #FFFFFF;
    border: 1px solid #D7DCE6;
    border-radius: 8px;
    padding: 7px 14px;
    color: #1F2937;
    font-size: 13px;
    font-weight: 500;
    min-height: 20px;
}
QPushButton:hover {
    background-color: #F8FAFC;
    border-color: #B8C2D3;
}
QPushButton:pressed {
    background-color: #EEF2F7;
}
QPushButton:disabled {
    color: #9CA3AF;
    background-color: #F3F4F6;
    border-color: #E5E7EB;
}
QPushButton[role="primary"] {
    background-color: #2563EB;
    border: 1px solid #2563EB;
    color: #FFFFFF;
    font-weight: 600;
    padding: 8px 22px;
}
QPushButton[role="primary"]:hover {
    background-color: #1D4ED8;
    border-color: #1D4ED8;
}
QPushButton[role="primary"]:pressed {
    background-color: #1E40AF;
}
QPushButton[role="danger"] {
    background-color: #FFF7F7;
    border: 1px solid #F3C6C6;
    color: #B91C1C;
}
QPushButton[role="danger"]:hover {
    background-color: #FEE2E2;
    border-color: #FCA5A5;
}
QPushButton[role="ghost"] {
    background-color: transparent;
    border: 1px solid transparent;
    color: #475569;
}
QPushButton[role="ghost"]:hover {
    background-color: #EEF2F7;
}
QPushButton[role="link"] {
    background-color: transparent;
    border: none;
    padding: 2px 4px;
    color: #2563EB;
    font-weight: 500;
}
QPushButton[role="link"]:hover {
    color: #1D4ED8;
    background-color: #EFF6FF;
}
QPushButton[role="linkDanger"] {
    background-color: transparent;
    border: none;
    padding: 2px 4px;
    color: #DC2626;
    font-weight: 500;
}
QPushButton[role="linkDanger"]:hover {
    color: #B91C1C;
    background-color: #FEF2F2;
}
QPushButton#removeRowButton {
    background-color: transparent;
    border: none;
    color: #DC2626;
    padding: 2px 6px;
    font-size: 12px;
    min-height: 18px;
}
QPushButton#removeRowButton:hover {
    background-color: #FEF2F2;
    border-radius: 6px;
}

/* ---------- 输入控件 ---------- */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QTimeEdit {
    background-color: #FFFFFF;
    border: 1px solid #D7DCE6;
    border-radius: 8px;
    padding: 6px 10px;
    min-height: 20px;
    color: #0F172A;
    font-size: 13px;
    selection-background-color: #BFDBFE;
    selection-color: #0F172A;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateEdit:focus, QTimeEdit:focus {
    border: 1px solid #2563EB;
    background-color: #FFFFFF;
}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QTimeEdit:disabled, QDateEdit:disabled {
    background-color: #F3F4F6;
    color: #9CA3AF;
}
QLineEdit[readOnly="true"] {
    background-color: #F8FAFC;
    color: #475569;
}
QComboBox QAbstractItemView {
    background-color: #FFFFFF;
    border: 1px solid #D7DCE6;
    border-radius: 8px;
    padding: 4px;
    selection-background-color: #E8EFFE;
    selection-color: #1D4ED8;
    outline: none;
}
QSpinBox::up-button, QSpinBox::down-button, QTimeEdit::up-button, QTimeEdit::down-button {
    width: 18px;
    border: none;
    background: transparent;
}
QCheckBox {
    spacing: 8px;
    color: #1F2937;
    font-size: 13px;
}
QCheckBox:disabled {
    color: #9CA3AF;
}
QSlider::groove:horizontal {
    height: 6px;
    background-color: #E2E8F0;
    border-radius: 3px;
}
QSlider::sub-page:horizontal {
    background-color: #2563EB;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    width: 18px;
    height: 18px;
    margin: -6px 0;
    border-radius: 9px;
    background-color: #FFFFFF;
    border: 2px solid #2563EB;
}
QSlider::handle:horizontal:hover {
    background-color: #EFF6FF;
}

/* ---------- 表格 ---------- */
QTableWidget {
    background-color: #FFFFFF;
    alternate-background-color: #F8FAFC;
    border: 1px solid #E5E9F2;
    border-radius: 10px;
    gridline-color: #EEF2F6;
    selection-background-color: #DBEAFE;
    selection-color: #1E3A8A;
    font-size: 13px;
}
QTableWidget::item {
    padding: 5px 8px;
    border: none;
}
QHeaderView::section {
    background-color: #F8FAFC;
    color: #475569;
    padding: 8px 8px;
    border: none;
    border-bottom: 1px solid #E5E9F2;
    font-weight: 600;
    font-size: 12px;
}
QTableCornerButton::section {
    background-color: #F8FAFC;
    border: none;
}

/* ---------- 滚动条 ---------- */
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px 0;
}
QScrollBar::handle:vertical {
    background: #CBD5E1;
    border-radius: 4px;
    min-height: 30px;
}
QScrollBar::handle:vertical:hover {
    background: #94A3B8;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QScrollBar:horizontal {
    background: transparent;
    height: 8px;
}
QScrollBar::handle:horizontal {
    background: #CBD5E1;
    border-radius: 4px;
    min-width: 30px;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0;
}

/* ---------- 托盘菜单 ---------- */
QMenu {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 8px;
    padding: 6px;
}
QMenu::item {
    padding: 8px 26px 8px 14px;
    border-radius: 6px;
    color: #1F2937;
    font-size: 13px;
}
QMenu::item:selected {
    background-color: #E8EFFE;
    color: #1D4ED8;
}
QMenu::item:disabled {
    color: #9CA3AF;
}
QMenu::separator {
    height: 1px;
    background-color: #E5E9F2;
    margin: 5px 8px;
}
QListWidget {
    background-color: #F8FAFC;
    border: 1px solid #E5E9F2;
    border-radius: 10px;
    padding: 4px;
    font-size: 12px;
}
QListWidget::item {
    padding: 4px 6px;
    border-radius: 4px;
}
"""

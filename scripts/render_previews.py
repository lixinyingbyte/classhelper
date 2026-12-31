"""生成界面预览图（docs/），用于文档与视觉验收。

运行：python scripts/render_previews.py
依赖 Pillow（仅生成预览图时需要）。
"""

from __future__ import annotations

import os
import sys
from datetime import date, datetime
from pathlib import Path

# 说明：预览图必须在有字体库的真实 Windows 平台插件下渲染；
# 不要设置 QT_QPA_PLATFORM=offscreen，否则离屏插件没有字体，中文会显示为方框。
# 脚本会在桌面上短暂显示窗口用于截图，完成后自动关闭。

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw, ImageFilter

from app.config import default_config, normalize_config
from app.countdowns import exam_import_summary
from app.importers.exam_import import load_exam_file
from app.importers.schedule_import import load_schedule_file
from app.models import PeriodTime

DOCS = ROOT / "docs"
DEMO_NOW = datetime(2026, 12, 31, 10, 20)  # 周四第 3 节，语文


def build_demo_config() -> dict:
    cfg = default_config()
    periods = [PeriodTime.from_dict(item) for item in cfg["periods"]]
    schedule = load_schedule_file(ROOT / "examples" / "课程表.json", periods, "json")
    cfg["periods"] = [p.to_dict() for p in schedule.period_list()]
    cfg["courses"] = [c.to_dict() for c in schedule.courses]
    exams = load_exam_file(ROOT / "examples" / "考试.csv").exams
    future, _past = exam_import_summary(exams, DEMO_NOW.date())
    cfg["exams"] = [e.to_dict() for e in future]
    cfg["schedule"]["source_path"] = str(ROOT / "examples" / "课程表.json")
    cfg["schedule"]["source_type"] = "json"
    cfg["schedule"]["last_import"] = "2026-12-31T09:00:00"
    cfg["exam_source_path"] = str(ROOT / "examples" / "考试.csv")
    cfg["exam_last_import"] = "2026-12-31T09:00:00"
    cfg["cleanup"]["enabled"] = True
    cfg["cleanup"]["mode"] = "daily"
    cfg["cleanup"]["time"] = "22:30"
    return normalize_config(cfg)


def make_desktop_background(width: int, height: int) -> Image.Image:
    """浅色课堂桌面示意背景（仅用于预览图），避免纯色底看不清半透明卡片。"""
    base = Image.new("RGB", (width, height), "#EAF1FC")
    pixels = base.load()
    for y in range(height):
        for x in range(width):
            t = (x / width) * 0.55 + (y / height) * 0.45
            r = int(236 - 26 * t)
            g = int(243 - 22 * t)
            b = int(253 - 8 * t)
            pixels[x, y] = (r, g, b)
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    draw.ellipse((-160, -180, 520, 460), fill=(147, 197, 253, 70))
    draw.ellipse((width - 420, height - 360, width + 200, height + 200), fill=(196, 181, 253, 72))
    draw.ellipse((width - 520, -160, width - 120, 240), fill=(125, 211, 252, 55))
    draw.rounded_rectangle((80, 150, 720, 610), radius=28, fill=(255, 255, 255, 125))
    draw.rounded_rectangle((80, 150, 720, 214), radius=28, fill=(255, 255, 255, 170))
    for i in range(4):
        y = 260 + i * 70
        draw.rounded_rectangle((120, y, 680 - i * 60, y + 18), radius=9, fill=(148, 163, 184, 55))
        draw.rounded_rectangle((120, y + 28, 480 - i * 40, y + 40), radius=6, fill=(148, 163, 184, 36))
    # 底部任务栏示意
    draw.rectangle((0, height - 44, width, height), fill=(255, 255, 255, 120))
    for i in range(6):
        x = 28 + i * 44
        draw.rounded_rectangle((x, height - 34, x + 26, height - 10), radius=7, fill=(96, 165, 250, 105))
    overlay = overlay.filter(ImageFilter.GaussianBlur(0.6))
    base = base.convert("RGBA")
    base.alpha_composite(overlay)
    return base


def render_overlay(app, config: dict) -> None:
    from app.ui.overlay import OverlayWindow

    overlay = OverlayWindow(config)
    overlay.refresh(DEMO_NOW)
    overlay.show_overlay()
    for _ in range(8):
        app.processEvents()
    from PySide6.QtGui import QImage

    image = overlay.grab().toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    raw_path = DOCS / "overlay_raw.png"
    image.save(str(raw_path))
    # 读取原始透明图（含阴影），合成到示意桌面右上角
    with Image.open(raw_path) as card:
        card = card.convert("RGBA")
        bg = make_desktop_background(1280, 760)
        x = 1280 - card.width - 26
        y = 22
        bg.alpha_composite(card, (x, y))
        bg.convert("RGB").save(DOCS / "overlay_preview.png", quality=95)
    print(f"悬浮窗尺寸：{overlay.width()} x {overlay.height()}；预览图 docs/overlay_preview.png")
    overlay.hide_overlay()
    overlay.deleteLater()
    raw_path.unlink(missing_ok=True)


def render_settings(app, config: dict) -> None:
    from app.ui.settings_dialog import SettingsDialog

    # 与真实部署一致的默认配置路径，仅用于界面展示，不会真正写入
    preview_config_path = Path(os.environ.get("APPDATA", str(ROOT))) / "573Helper" / "config.json"
    dialog = SettingsDialog(config, preview_config_path, task_status_text="关机任务已同步：10:00、12:00、21:00")
    dialog.show()
    for _ in range(8):
        app.processEvents()
    names = ["schedule", "exams", "reminder", "archive", "overlay"]
    for index, name in enumerate(names):
        dialog._select_page(index)
        for _ in range(8):
            app.processEvents()
        target = DOCS / f"settings_{index + 1}_{name}.png"
        dialog.grab().save(str(target))
        print(f"设置页 {index + 1}：{target.name} ({dialog.width()} x {dialog.height()})")
    dialog.hide()


def main() -> None:
    DOCS.mkdir(exist_ok=True)
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication

    from app.ui.icons import make_app_icon
    from app.ui.theme import APP_STYLESHEET

    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 9))
    app.setStyleSheet(APP_STYLESHEET)
    app.setWindowIcon(make_app_icon())
    config = build_demo_config()
    render_overlay(app, config)
    render_settings(app, config)
    del app


if __name__ == "__main__":
    main()

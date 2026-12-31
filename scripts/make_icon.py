"""生成应用图标：assets/app.png 与多尺寸 assets/app.ico。

运行：python scripts/make_icon.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> None:
    from PySide6.QtWidgets import QApplication
    from PIL import Image

    from app.ui.icons import make_app_pixmap

    app = QApplication.instance() or QApplication([])
    assets = ROOT / "assets"
    assets.mkdir(exist_ok=True)
    png_path = assets / "app.png"
    ico_path = assets / "app.ico"
    pixmap = make_app_pixmap(256)
    if not pixmap.save(str(png_path), "PNG"):
        raise RuntimeError("保存 PNG 图标失败")
    with Image.open(png_path) as image:
        image.convert("RGBA").save(
            ico_path,
            format="ICO",
            sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
        )
    print(f"已生成：{png_path}")
    print(f"已生成：{ico_path}")
    del app


if __name__ == "__main__":
    main()

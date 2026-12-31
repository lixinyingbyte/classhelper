# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：生成单文件窗口程序 dist/573Helper.exe。

用法（在项目根目录）：
    python -m PyInstaller --noconfirm --clean 573Helper.spec
或直接双击 build.bat。
"""

from pathlib import Path

ROOT = Path(SPECPATH)  # noqa: F821 - SPECPATH 由 PyInstaller 注入

# watchdog 在 Windows 上通过动态导入加载底层 Observer 实现，需要显式声明；
# openpyxl 的读写器也有一些按需导入的子模块。多写不会出错，漏写会运行时 ImportError。
hidden_imports = [
    "watchdog.observers",
    "watchdog.observers.api",
    "watchdog.observers.winapi",
    "watchdog.observers.read_directory_changes",
    "watchdog.utils.dirsnapshot",
    "openpyxl.cell._writer",
    "openpyxl.worksheet._reader",
    "openpyxl.worksheet._writer",
]

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    # 图标资源打进包内，便于将来扩展；运行时图标由 app/ui/icons.py 直接绘制，不依赖文件
    datas=[(str(ROOT / "assets"), "assets")],
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # 排除用不到的重型模块，减小体积；tkinter 与本项目无关
    excludes=["tkinter", "pytest", "PIL"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="573Helper",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,          # 窗口程序：不弹出黑色控制台
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "assets" / "app.ico"),
)

"""573Helper 程序入口。

用法::

    python main.py
    python main.py --data-dir D:\\573HelperData
    pythonw main.py
"""

from __future__ import annotations

import argparse
import ctypes
import os
import sys
from pathlib import Path


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="573Helper", description="教室多媒体课程悬浮窗与展台归档助手")
    parser.add_argument("--data-dir", help="覆盖数据目录（配置文件与日志保存位置）")
    parser.add_argument("--version", action="store_true", help="显示版本号后退出")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(list(sys.argv[1:] if argv is None else argv))

    # 数据目录必须在导入 app.paths 之前设置好
    if args.data_dir:
        os.environ["HELPER573_DATA_DIR"] = str(Path(args.data_dir).expanduser().resolve())

    try:
        from PySide6.QtCore import QLockFile
        from PySide6.QtGui import QFont
        from PySide6.QtWidgets import QApplication, QMessageBox
    except ImportError as exc:  # pragma: no cover
        print(f"缺少 PySide6：{exc}\n请先执行：pip install -r requirements.txt", file=sys.stderr)
        return 1

    from app import APP_DISPLAY_NAME, APP_NAME, __version__
    from app import paths
    from app.config import load_config, save_config
    from app.controller import AppController
    from app.logging_setup import setup_logging
    from app.ui.icons import make_app_icon
    from app.ui.theme import APP_STYLESHEET

    if args.version:
        print(f"{APP_NAME} {__version__}")
        return 0

    # 让 Windows 任务栏/通知正确识别本程序
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("573Helper.ClassroomAssistant.1")
        except Exception:  # noqa: BLE001
            pass

    app = QApplication([sys.argv[0]])
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_DISPLAY_NAME)
    app.setOrganizationName(APP_NAME)
    app.setWindowIcon(make_app_icon())
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 9))
    app.setStyleSheet(APP_STYLESHEET)
    app.setQuitOnLastWindowClosed(False)

    log = setup_logging(paths.log_dir())
    log.info("启动 %s %s，Python %s", APP_NAME, __version__, sys.version.split()[0])

    # 单实例：防止重复悬浮窗、重复监控和重复清理
    lock = QLockFile(str(paths.lock_path()))
    lock.setStaleLockTime(30000)
    if not lock.tryLock(100):
        log.warning("检测到已有实例在运行，退出本次启动")
        QMessageBox.warning(
            None, f"{APP_NAME} 已在运行",
            f"{APP_NAME} 已经在后台运行。\n请查看屏幕右上角悬浮窗，或通过系统托盘图标打开设置。",
        )
        return 0

    try:
        config_file = paths.config_path()
        first_run = not config_file.exists()
        config = load_config(config_file)
        if first_run:
            log.info("首次运行，写入默认配置：%s", config_file)
            config = save_config(config, config_file)

        controller = AppController(app, config, config_file, first_run=first_run)
        app.aboutToQuit.connect(controller.on_about_to_quit)
        controller.start()
        return int(app.exec())
    except Exception as exc:  # noqa: BLE001 - 启动阶段给出可读错误
        log.exception("程序启动或运行失败")
        QMessageBox.critical(None, f"{APP_NAME} 启动失败", f"程序遇到无法恢复的错误：\n{exc}\n\n详细信息已写入日志：\n{paths.log_dir()}")
        return 1
    finally:
        lock.unlock()


if __name__ == "__main__":
    raise SystemExit(main())

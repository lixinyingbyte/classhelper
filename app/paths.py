"""应用数据目录与默认路径。

所有可变数据（配置、日志、归档）都放在用户目录下，避免把路径写死在业务代码里。
可通过环境变量 ``HELPER573_DATA_DIR`` 或命令行 ``--data-dir`` 覆盖数据目录，
这在测试、便携运行和多账号场景下很有用。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_DIR_NAME = "573Helper"
DATA_DIR_ENV = "HELPER573_DATA_DIR"


def data_dir() -> Path:
    """返回配置和日志所在的数据目录，并确保目录存在。"""
    override = os.environ.get(DATA_DIR_ENV)
    if override:
        base = Path(override).expanduser()
    else:
        appdata = os.environ.get("APPDATA")
        if appdata:
            base = Path(appdata) / APP_DIR_NAME
        else:
            base = Path.home() / ".config" / APP_DIR_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


def config_path() -> Path:
    return data_dir() / "config.json"


def log_dir() -> Path:
    path = data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def lock_path() -> Path:
    return data_dir() / "573Helper.lock"


def default_archive_dir() -> Path:
    """展台照片默认归档根目录：用户“图片”目录下的“展台归档”。"""
    pictures = Path.home() / "Pictures"
    return pictures / "展台归档"


def default_weixiao_candidates() -> list[Path]:
    """希沃展台照片目录候选，按优先级排列。"""
    return [
        Path(r"D:\EasiCameraPhoto"),
        Path(r"C:\EasiCameraPhoto"),
        Path.home() / "Pictures" / "展台照片",
    ]


def resource_path(relative: str) -> Path:
    """兼容源码运行与 PyInstaller 单文件模式的资源路径。"""
    bundle_dir = getattr(sys, "_MEIPASS", None)
    base = Path(bundle_dir) if bundle_dir else Path(__file__).resolve().parent.parent
    return base / relative

"""日志初始化：同时写入滚动文件与控制台，便于排查导入、归档、清理和关机任务问题。"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

_CONFIGURED = False
LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"


def setup_logging(log_directory: Path, level: int = logging.INFO) -> logging.Logger:
    """初始化 ``helper573`` 日志记录器，重复调用不会叠加 handler。"""
    global _CONFIGURED
    root = logging.getLogger("helper573")
    root.setLevel(level)
    if _CONFIGURED:
        return root

    log_directory.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter(LOG_FORMAT, datefmt="%Y-%m-%d %H:%M:%S")

    file_handler = RotatingFileHandler(
        log_directory / "573Helper.log",
        maxBytes=1_500_000,
        backupCount=4,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    # 打包为无控制台 exe 时 sys.stderr 可能为 None
    if sys.stderr is not None:
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        root.addHandler(stream_handler)

    root.propagate = False
    _CONFIGURED = True
    return root

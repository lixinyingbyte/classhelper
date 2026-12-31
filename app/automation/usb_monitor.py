"""U 盘插入检测（Windows 可移动磁盘）。

采用每 2 秒轮询盘符的方式：通过 ``GetLogicalDrives`` 与 ``GetDriveTypeW``
识别 ``DRIVE_REMOVABLE``。相比窗口消息，轮询在无边框/托盘程序里更稳定。
软件启动时已插入的 U 盘只作为基线，不会弹窗；之后新插入的才会触发 ``usb_inserted``。
"""

from __future__ import annotations

import ctypes
import logging
import sys
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal

LOG = logging.getLogger("helper573.usb")
DRIVE_REMOVABLE = 2


@dataclass(frozen=True)
class UsbDrive:
    root: str  # 例如 "E:\\"
    label: str

    @property
    def display(self) -> str:
        return f"{self.label}（{self.root}）" if self.label else self.root


def _volume_label(root: str) -> str:
    try:
        kernel32 = ctypes.windll.kernel32
        buffer = ctypes.create_unicode_buffer(261)
        ok = kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(root), buffer, 261, None, None, None, None, 0
        )
        return buffer.value.strip() if ok else ""
    except Exception:  # noqa: BLE001
        return ""


def list_removable_drives() -> list[UsbDrive]:
    """返回当前所有可移动磁盘（U 盘）；非 Windows 返回空列表。"""
    if sys.platform != "win32":
        return []
    try:
        kernel32 = ctypes.windll.kernel32
        mask = int(kernel32.GetLogicalDrives())
    except Exception as exc:  # noqa: BLE001
        LOG.warning("枚举磁盘盘符失败：%s", exc)
        return []
    drives: list[UsbDrive] = []
    for index in range(26):
        if not (mask & (1 << index)):
            continue
        letter = chr(ord("A") + index)
        if letter in ("A", "B"):  # 软驱盘符不作为 U 盘处理
            continue
        root = f"{letter}:\\"
        try:
            drive_type = int(kernel32.GetDriveTypeW(ctypes.c_wchar_p(root)))
        except Exception:  # noqa: BLE001
            continue
        if drive_type == DRIVE_REMOVABLE:
            drives.append(UsbDrive(root=root, label=_volume_label(root)))
    return drives


class UsbMonitor(QObject):
    """轮询可移动磁盘变化并发出插入/移除信号。"""

    usb_inserted = Signal(str, str)  # root, label
    usb_removed = Signal(str)        # root

    def __init__(
        self,
        interval_ms: int = 2000,
        lister: Callable[[], list[UsbDrive]] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._interval_ms = max(500, int(interval_ms))
        self._lister = lister or list_removable_drives
        self._drives: dict[str, UsbDrive] = {}
        self._timer = QTimer(self)
        self._timer.setInterval(self._interval_ms)
        self._timer.timeout.connect(self.check_now)
        self._running = False

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        try:
            self._drives = {drive.root.lower(): drive for drive in self._lister()}
        except Exception as exc:  # noqa: BLE001
            LOG.warning("初始化 U 盘检测失败：%s", exc)
            self._drives = {}
        self._timer.start()

    def stop(self) -> None:
        self._running = False
        self._timer.stop()

    def drives(self) -> list[UsbDrive]:
        """当前已知的可移动磁盘列表。"""
        return sorted(self._drives.values(), key=lambda d: d.root)

    def check_now(self) -> None:
        """立即比较一次磁盘列表；由定时器调用，也可在测试中直接调用。"""
        if not self._running:
            return
        try:
            current = {drive.root.lower(): drive for drive in self._lister()}
        except Exception as exc:  # noqa: BLE001
            LOG.warning("检测 U 盘时出错：%s", exc)
            return
        for key, drive in current.items():
            if key not in self._drives:
                LOG.info("检测到 U 盘插入：%s", drive.display)
                self.usb_inserted.emit(drive.root, drive.label)
        for key, drive in self._drives.items():
            if key not in current:
                LOG.info("检测到 U 盘移除：%s", drive.display)
                self.usb_removed.emit(drive.root)
        self._drives = current


__all__ = ["UsbDrive", "UsbMonitor", "list_removable_drives"]

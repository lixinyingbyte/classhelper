"""展台照片目录监控：优先 watchdog，失败时自动降级为定时轮询。

新图片不会立刻交给归档器，而是等待 1–2 秒并确认大小/修改时间稳定后再发出
``image_detected``，避免处理只写了一半的文件。watchdog 回调在后台线程，
通过 Qt 信号排队回到主线程。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal

from .photo_archive import is_image_file

LOG = logging.getLogger("helper573.monitor")

try:  # watchdog 是可选的：导入失败时直接使用轮询兜底
    from watchdog.events import FileSystemEventHandler
    from watchdog.observers import Observer

    WATCHDOG_AVAILABLE = True
except Exception as _exc:  # noqa: BLE001  # pragma: no cover
    WATCHDOG_AVAILABLE = False
    WATCHDOG_IMPORT_ERROR = str(_exc)
    FileSystemEventHandler = object  # type: ignore[assignment,misc]
    Observer = None  # type: ignore[assignment,misc]
else:
    WATCHDOG_IMPORT_ERROR = ""


def _norm_key(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _is_within(path: str | os.PathLike[str], root: str | os.PathLike[str]) -> bool:
    try:
        common = os.path.commonpath([os.path.normcase(os.path.abspath(str(path))),
                                     os.path.normcase(os.path.abspath(str(root)))])
    except ValueError:
        return False
    return common == os.path.normcase(os.path.abspath(str(root)))


class _WatchdogHandler(FileSystemEventHandler):  # type: ignore[misc]
    """watchdog 事件转发器，只关心目录内新出现的图片。"""

    def __init__(self, root: Path, callback) -> None:
        super().__init__()
        self._root = root
        self._callback = callback

    def _emit_if_image(self, path: str) -> None:
        if _is_within(path, self._root) and is_image_file(path):
            self._callback(path)

    def on_created(self, event) -> None:  # noqa: D401
        if not getattr(event, "is_directory", False):
            self._emit_if_image(event.src_path)

    def on_moved(self, event) -> None:  # 某些相机/程序先写临时文件再改名
        if not getattr(event, "is_directory", False):
            self._emit_if_image(event.dest_path)


class PhotoDirectoryMonitor(QObject):
    """监控单个展台照片目录。"""

    image_detected = Signal(str)
    monitor_error = Signal(str)
    watchdog_active_changed = Signal(bool)

    _raw_watchdog_path = Signal(str)

    def __init__(
        self,
        directory: str | os.PathLike[str],
        debounce_ms: int = 1500,
        poll_interval_ms: int = 2000,
        use_watchdog: bool = True,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._root = Path(directory)
        self._debounce_ms = max(50, int(debounce_ms))
        self._poll_interval_ms = max(50, int(poll_interval_ms))
        self._watchdog_requested = bool(use_watchdog)
        self._allow_watchdog = use_watchdog and WATCHDOG_AVAILABLE
        self._running = False
        self._watchdog_active = False
        self._observer = None
        self._known: dict[str, tuple[int, int]] = {}          # 已处理或启动时已存在的文件
        self._pending: dict[str, dict] = {}                   # 等待稳定的文件
        self._missing_reported = False

        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._poll)
        self._raw_watchdog_path.connect(self._on_watchdog_path, Qt.ConnectionType.QueuedConnection)

    # ------------------------------------------------------------------ 属性
    @property
    def directory(self) -> Path:
        return self._root

    @property
    def watchdog_active(self) -> bool:
        return self._watchdog_active

    @property
    def running(self) -> bool:
        return self._running

    # ------------------------------------------------------------------ 扫描
    def _snapshot(self) -> dict[str, tuple[int, int]]:
        snapshot: dict[str, tuple[int, int]] = {}
        if not self._root.is_dir():
            return snapshot
        for dirpath, dirnames, filenames in os.walk(self._root):
            dirnames.sort()
            for filename in sorted(filenames):
                if not is_image_file(filename):
                    continue
                full = os.path.join(dirpath, filename)
                try:
                    stat = os.stat(full)
                except OSError:
                    continue
                snapshot[_norm_key(full)] = (stat.st_mtime_ns, stat.st_size)
        return snapshot

    # ------------------------------------------------------------------ 生命周期
    def start(self) -> None:
        if self._running:
            return
        if not self._root.is_dir():
            raise FileNotFoundError(f"监控目录不存在：{self._root}")
        self._running = True
        self._missing_reported = False
        self._known = self._snapshot()   # 启动前已存在的照片不自动处理
        self._pending.clear()

        if self._allow_watchdog:
            try:
                self._observer = Observer()
                handler = _WatchdogHandler(self._root, self._raw_watchdog_path.emit)
                self._observer.daemon = True
                self._observer.schedule(handler, str(self._root), recursive=True)
                self._observer.start()
                self._set_watchdog_active(True)
                LOG.info("watchdog 已启动监控：%s", self._root)
            except Exception as exc:  # noqa: BLE001 - 降级轮询
                LOG.warning("watchdog 启动失败，改用定时轮询：%s", exc)
                self._observer = None
                self._set_watchdog_active(False)
                self.monitor_error.emit(f"watchdog 启动失败，已改用定时轮询：{exc}")
        else:
            if self._watchdog_requested and not WATCHDOG_AVAILABLE:
                LOG.warning("watchdog 不可用（%s），使用定时轮询", WATCHDOG_IMPORT_ERROR)
            elif not self._watchdog_requested:
                LOG.info("已按配置禁用 watchdog，使用定时轮询监控：%s", self._root)
            self._set_watchdog_active(False)

        self._poll_timer.setInterval(5000 if self._watchdog_active else self._poll_interval_ms)
        self._poll_timer.start()
        # 启动瞬间可能刚好有文件写入，延迟一次补充扫描（快照之后出现的不在 _known 中）
        QTimer.singleShot(self._debounce_ms, self._poll)

    def stop(self) -> None:
        if not self._running and self._observer is None:
            return
        self._running = False
        self._poll_timer.stop()
        observer, self._observer = self._observer, None
        if observer is not None:
            try:
                observer.stop()
                observer.join(timeout=2)
            except Exception as exc:  # noqa: BLE001
                LOG.warning("停止 watchdog 时出错：%s", exc)
        self._pending.clear()
        self._set_watchdog_active(False)

    def _set_watchdog_active(self, active: bool) -> None:
        if self._watchdog_active != active:
            self._watchdog_active = active
            self.watchdog_active_changed.emit(active)

    # ------------------------------------------------------------------ 事件入口
    def _on_watchdog_path(self, path: str) -> None:
        if not self._running:
            return
        if not _is_within(path, self._root) or not is_image_file(path):
            return
        self._schedule(path)

    def _poll(self) -> None:
        if not self._running:
            return
        # watchdog 线程如果意外退出，自动切回更快的轮询
        if self._watchdog_active and (self._observer is None or not self._observer.is_alive()):
            LOG.warning("watchdog 线程已停止，切换到定时轮询")
            self._set_watchdog_active(False)
            self._poll_timer.setInterval(self._poll_interval_ms)
            self.monitor_error.emit("watchdog 线程意外停止，已切换到定时轮询")
            self._observer = None

        if not self._root.is_dir():
            if not self._missing_reported:
                self._missing_reported = True
                self.monitor_error.emit(f"监控目录已不存在：{self._root}")
            return
        self._missing_reported = False

        snapshot = self._snapshot()
        # 已删除的文件从已知表移除，这样同名文件再次出现时还能被处理
        for key in list(self._known):
            if key not in snapshot:
                self._known.pop(key, None)
        # 新出现，或同名文件被覆盖（大小/修改时间变化）
        for key, signature in snapshot.items():
            if key in self._pending:
                continue
            if self._known.get(key) != signature:
                self._known.pop(key, None)
                self._schedule(key)

    def _schedule(self, path: str | os.PathLike[str]) -> None:
        key = _norm_key(path)
        if key in self._pending or key in self._known:
            return
        try:
            stat = os.stat(path)
        except OSError:
            return
        self._pending[key] = {
            "path": str(path),
            "signature": (stat.st_mtime_ns, stat.st_size),
            "attempts": 0,
        }
        QTimer.singleShot(self._debounce_ms, lambda k=key: self._check_stable(k))

    def _check_stable(self, key: str) -> None:
        if not self._running:
            return
        info = self._pending.get(key)
        if info is None:
            return
        path = info["path"]
        try:
            stat = os.stat(path)
        except OSError:
            self._pending.pop(key, None)  # 文件被删除或暂时不可访问
            return
        if not os.path.isfile(path) or not is_image_file(path):
            self._pending.pop(key, None)
            return
        signature = (stat.st_mtime_ns, stat.st_size)
        if signature != info["signature"] and info["attempts"] < 6:
            # 文件还在写入：更新基线，再等一个延迟周期
            info["signature"] = signature
            info["attempts"] += 1
            QTimer.singleShot(self._debounce_ms, lambda k=key: self._check_stable(k))
            return

        self._pending.pop(key, None)
        if stat.st_size <= 0:
            # 0 字节通常是占位文件，不交给归档器；稍后的轮询会再次尝试
            LOG.debug("文件仍为空，暂不处理：%s", path)
            return
        if self._known.get(key) == signature:
            return
        self._known[key] = signature
        LOG.info("发现新图片：%s（等待 %d ms 后大小已稳定）", path, self._debounce_ms)
        self.image_detected.emit(path)


__all__ = ["PhotoDirectoryMonitor", "WATCHDOG_AVAILABLE"]

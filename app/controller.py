"""运行时总控：把悬浮窗、托盘、定时器、文件监控、归档清理和设置窗口串起来。"""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from . import paths
from .automation.cache_cleaner import cleanup_cache
from .automation.directory_monitor import PhotoDirectoryMonitor
from .automation.photo_archive import PhotoArchiver
from .automation.usb_monitor import UsbMonitor, list_removable_drives
from .config import effective_shutdown_plan, normalize_config, resolve_archive_root, save_config
from .importers.common import ImportFailure
from .importers.schedule_import import load_schedule_file
from .models import Course, PeriodTime
from .parsing import parse_period
from .task_scheduler import ShutdownTaskManager, TaskSyncResult
from .ui.common import ResultListDialog, format_cleanup_report
from .ui.icons import make_app_icon
from .ui.overlay import OverlayWindow
from .ui.settings_dialog import SettingsDialog
from .ui.usb_export_dialog import USBExportDialog

LOG = logging.getLogger("helper573.controller")


class AppController(QObject):
    def __init__(
        self,
        app: QApplication,
        config: dict[str, Any],
        config_path: str | Path,
        first_run: bool = False,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.app = app
        self.config = normalize_config(config)
        self.config_path = Path(config_path)
        self.first_run = first_run
        self.task_manager = ShutdownTaskManager()

        self._dialog: SettingsDialog | None = None
        self._dialog_notified = False
        self._tray: QSystemTrayIcon | None = None
        self._tray_menu: QMenu | None = None
        self._toggle_action: QAction | None = None
        self._shutting_down = False

        self._monitor: PhotoDirectoryMonitor | None = None
        self._monitor_dir: Path | None = None
        self._usb_monitor: UsbMonitor | None = None
        self._usb_prompt_open = False

        self._last_task_result: TaskSyncResult | None = None
        self._task_status_text = ""

        self.overlay = OverlayWindow(self.config)
        self._setup_tray()

        # 每 5 秒检查跑操/每日清理；每分钟对齐刷新倒计时（跨天自动更新）
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(5000)
        self._tick_timer.timeout.connect(self._on_tick)
        self._minute_timer = QTimer(self)
        self._minute_timer.setSingleShot(True)
        self._minute_timer.timeout.connect(self._on_minute_tick)

    # ================================================================== 启动
    def start(self) -> None:
        LOG.info("573Helper 启动，数据目录：%s", self.config_path.parent)
        if self.config["overlay"].get("visible", True):
            self.overlay.update_config(self.config)
            self.overlay.show_overlay()
        else:
            self.overlay.hide_overlay()
        self._update_toggle_action()
        self._update_tray_tooltip()

        self._start_minute_timer()
        self._tick_timer.start()

        # 每次启动都同步一次任务计划程序，确保命令/时间是最新的；失败会记录日志并托盘提示
        self.sync_shutdown_tasks(notify_failure=True, modal_on_failure=False)

        self._start_photo_monitor(notify_missing=True)
        self._start_usb_monitor()

        cleanup = self.config["cleanup"]
        if cleanup.get("enabled") and cleanup.get("mode") == "startup":
            QTimer.singleShot(3500, lambda: self._run_cleanup("startup"))
        elif cleanup.get("enabled") and cleanup.get("mode") == "daily":
            # 如果软件恰好在清理时间点之后启动，不补做；等下一个定时点即可
            pass

        if self._tray is not None:
            self._tray.showMessage(
                "573Helper 已启动",
                "悬浮窗与课程提醒已就绪；右键托盘图标可打开设置。",
                QSystemTrayIcon.MessageIcon.Information,
                3500,
            )
        if self.first_run:
            QTimer.singleShot(700, self.open_settings)

    def _start_minute_timer(self) -> None:
        now = datetime.now()
        delay_ms = (60 - now.second) * 1000 - now.microsecond // 1000 + 80
        self._minute_timer.start(max(300, delay_ms))

    def _on_minute_tick(self) -> None:
        self._refresh_overlay()
        self._start_minute_timer()

    def _refresh_overlay(self, now: datetime | None = None) -> None:
        try:
            self.overlay.refresh(now)
            self._update_tray_tooltip()
        except Exception:  # noqa: BLE001 - 悬浮窗刷新不能拖垮主循环
            LOG.exception("刷新悬浮窗失败")

    def _update_tray_tooltip(self) -> None:
        if self._tray is not None:
            self._tray.setToolTip(self.overlay.tooltip_text())

    # ================================================================== 托盘
    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            LOG.warning("当前环境不支持系统托盘，托盘菜单不可用")
            return
        tray = QSystemTrayIcon(make_app_icon(), self)
        tray.setToolTip("573Helper 课程助手")
        menu = QMenu()
        toggle_action = QAction("隐藏悬浮窗", menu)
        toggle_action.triggered.connect(lambda checked=False: self.toggle_overlay())
        settings_action = QAction("打开设置", menu)
        settings_action.triggered.connect(lambda checked=False: self.open_settings())
        reload_action = QAction("重新加载课表", menu)
        reload_action.triggered.connect(lambda checked=False: self.reload_schedule())
        export_action = QAction("导出照片到 U 盘…", menu)
        export_action.triggered.connect(lambda checked=False: self.export_to_usb())
        cleanup_action = QAction("立即清理缓存…", menu)
        cleanup_action.triggered.connect(lambda checked=False: self.manual_cleanup_from_tray())
        quit_action = QAction("退出", menu)
        quit_action.triggered.connect(lambda checked=False: self.quit_app())
        menu.addAction(toggle_action)
        menu.addAction(settings_action)
        menu.addAction(reload_action)
        menu.addSeparator()
        menu.addAction(export_action)
        menu.addAction(cleanup_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._tray = tray
        self._tray_menu = menu
        self._toggle_action = toggle_action
        self._update_toggle_action()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.open_settings()

    def _update_toggle_action(self) -> None:
        if self._toggle_action is not None:
            visible = self.overlay.isVisible()
            self._toggle_action.setText("隐藏悬浮窗" if visible else "显示悬浮窗")

    def _show_tray_message(
        self,
        title: str,
        message: str,
        icon: QSystemTrayIcon.MessageIcon = QSystemTrayIcon.MessageIcon.Information,
        msec: int = 6000,
    ) -> None:
        if self._tray is not None and self._tray.isVisible():
            self._tray.showMessage(title, message, icon, msec)
        else:
            LOG.info("托盘不可用，消息未弹出：%s - %s", title, message.replace("\n", " "))

    def toggle_overlay(self) -> None:
        show = not self.overlay.isVisible()
        self.config["overlay"]["visible"] = show
        if show:
            self.overlay.update_config(self.config)
            self.overlay.show_overlay()
        else:
            self.overlay.hide_overlay()
        self._save_config_quietly()
        self._update_toggle_action()
        LOG.info("悬浮窗已%s", "显示" if show else "隐藏")

    # ================================================================== 设置窗口
    def open_settings(self) -> None:
        if self._dialog is None:
            self._dialog = SettingsDialog(self.config, self.config_path, task_status_text=self._task_status_text)
            self._dialog.settings_saved.connect(self._on_settings_saved)
            self._dialog.hidden_to_tray.connect(self._on_dialog_hidden)
        else:
            self._dialog.reload(self.config, self._task_status_text)
        self._dialog.show()
        self._dialog.raise_()
        self._dialog.activateWindow()
        LOG.info("打开设置窗口")

    def _on_dialog_hidden(self) -> None:
        if self._tray is None:
            # 没有系统托盘时，关闭设置窗口后将无法再唤出程序，直接退出以释放常驻进程
            LOG.warning("系统托盘不可用，关闭设置窗口后退出程序")
            self.quit_app()
            return
        if not self._dialog_notified:
            self._dialog_notified = True
            self._show_tray_message(
                "573Helper 仍在后台运行",
                "设置窗口已最小化到系统托盘；悬浮窗、提醒与归档继续工作，右键托盘图标可再次打开。",
                QSystemTrayIcon.MessageIcon.Information,
                5000,
            )

    def _on_settings_saved(self, new_config: dict[str, Any]) -> None:
        old_config = self.config
        cfg = normalize_config(new_config)
        # 设置窗口打开期间可能已经触发过提醒/清理，保留最新的运行态去重日期
        cfg["running"]["last_reminded_date"] = old_config["running"].get("last_reminded_date", "")
        cfg["cleanup"]["last_run_date"] = old_config["cleanup"].get("last_run_date", "")
        self.config = cfg
        saved = self._save_config_quietly(show_error=True)

        self.overlay.update_config(self.config)
        if self.config["overlay"].get("visible", True):
            self.overlay.show_overlay()
        else:
            self.overlay.hide_overlay()
        self._update_toggle_action()
        self._update_tray_tooltip()

        if self._monitor_settings_changed(old_config, self.config):
            LOG.info("展台监控配置已变化，重启目录监控")
            self._start_photo_monitor(notify_missing=True)

        old_cleanup = old_config.get("cleanup", {})
        new_cleanup = self.config.get("cleanup", {})
        if (new_cleanup.get("enabled") and new_cleanup.get("mode") == "startup"
                and (not old_cleanup.get("enabled") or old_cleanup.get("mode") != "startup")):
            QTimer.singleShot(1500, lambda: self._run_cleanup("startup"))

        result = self.sync_shutdown_tasks(notify_failure=True, modal_on_failure=True)
        if saved and result.ok:
            self._show_tray_message("设置已保存", "配置已更新并立即生效。", QSystemTrayIcon.MessageIcon.Information, 3500)
        LOG.info("设置已保存：%s", self.config_path)

    def _save_config_quietly(self, show_error: bool = False) -> bool:
        try:
            self.config = save_config(self.config, self.config_path)
            return True
        except OSError as exc:
            LOG.error("保存配置失败：%s", exc)
            message = f"配置保存失败：{exc}\n\n请检查磁盘空间与目录写入权限：{self.config_path.parent}"
            if show_error:
                QMessageBox.warning(self._dialog if self._dialog and self._dialog.isVisible() else None,
                                    "配置保存失败", message)
            else:
                self._show_tray_message("配置保存失败", message, QSystemTrayIcon.MessageIcon.Warning, 8000)
            return False

    # ================================================================== 关机任务
    def sync_shutdown_tasks(self, notify_failure: bool = True, modal_on_failure: bool = False) -> TaskSyncResult:
        plan = effective_shutdown_plan(self.config)
        try:
            result = self.task_manager.sync(plan)
        except Exception as exc:  # noqa: BLE001 - 任务计划程序异常不能导致程序崩溃
            LOG.exception("同步关机任务时发生未预期错误")
            result = TaskSyncResult(desired_plan=dict(plan), failed=[f"同步关机任务时发生未预期错误：{exc}"])
        self._last_task_result = result
        self._task_status_text = result.summary()
        if result.ok:
            LOG.info("%s（计划：%s）", result.summary(), plan)
        else:
            LOG.error("关机任务同步存在失败：%s", "；".join(result.failed))
            if notify_failure:
                message = result.summary() + "\n\n请检查 Windows 任务计划程序（taskschd.msc）或权限设置。"
                if modal_on_failure:
                    QMessageBox.warning(
                        self._dialog if self._dialog and self._dialog.isVisible() else None,
                        "关机任务同步失败", message,
                    )
                elif self._tray is None:
                    # 没有托盘可用时用弹窗保证用户能看到失败原因
                    QMessageBox.warning(None, "关机任务同步失败", message)
                self._show_tray_message("关机任务同步失败", message, QSystemTrayIcon.MessageIcon.Warning, 10000)
        return result

    # ================================================================== 跑操与清理定时检查
    def _on_tick(self) -> None:
        now = datetime.now()
        try:
            self._check_running_reminder(now)
        except Exception:  # noqa: BLE001
            LOG.exception("检查跑操提醒时出错")
        try:
            self._check_cleanup_schedule(now)
        except Exception:  # noqa: BLE001
            LOG.exception("检查缓存清理计划时出错")

    def _check_running_reminder(self, now: datetime) -> bool:
        running = self.config["running"]
        if not running.get("enabled", True):
            return False
        target = str(running.get("time", "10:00"))
        if now.strftime("%H:%M") != target:
            return False
        today_key = now.strftime("%Y-%m-%d")
        if running.get("last_reminded_date") == today_key:
            return False

        # 先更新去重日期并保存，避免同一天重复提醒（包括重启后的重复）
        running["last_reminded_date"] = today_key
        self._save_config_quietly()

        plan = effective_shutdown_plan(self.config)
        will_shutdown = target in plan
        task_ok = self._last_task_result is not None and target in self._last_task_result.ensured
        if will_shutdown and task_ok:
            shutdown_text = "电脑将在 60 秒后自动关机，如需取消请按 Win+R 运行 shutdown /a"
        elif will_shutdown:
            shutdown_text = "自动关机任务尚未注册成功，请打开设置检查关机任务状态"
        else:
            shutdown_text = "本次不会自动关机"
        detail = f"请各班有序前往操场。{shutdown_text}。"
        self.overlay.show_running_alert("跑操时间到", detail)
        self._show_tray_message("跑操提醒", f"学校跑操时间到！{shutdown_text}。", QSystemTrayIcon.MessageIcon.Information, 15000)
        if running.get("sound", True):
            self._play_beep()
        LOG.info("已触发跑操提醒（%s），自动关机任务：%s", target, "已注册" if will_shutdown and task_ok else ("未注册" if will_shutdown else "未启用"))
        return True

    def _play_beep(self) -> None:
        def beep() -> None:
            try:
                import winsound  # 仅 Windows 可用

                for frequency, duration in ((880, 220), (660, 180), (880, 340)):
                    winsound.Beep(frequency, duration)
            except Exception as exc:  # noqa: BLE001
                LOG.debug("声音提醒播放失败：%s", exc)

        threading.Thread(target=beep, daemon=True, name="573HelperBeep").start()

    def _check_cleanup_schedule(self, now: datetime) -> bool:
        cleanup = self.config["cleanup"]
        if not cleanup.get("enabled") or cleanup.get("mode") != "daily":
            return False
        if now.strftime("%H:%M") != str(cleanup.get("time", "22:30")):
            return False
        today_key = now.strftime("%Y-%m-%d")
        if cleanup.get("last_run_date") == today_key:
            return False
        cleanup["last_run_date"] = today_key
        self._save_config_quietly()
        result = self._run_cleanup("daily", now=now)
        return result is not None

    def _run_cleanup(self, trigger: str, now: datetime | None = None, show_toast: bool = True):
        cleanup = self.config["cleanup"]
        source = self._resolve_source_dir()
        if source is None or not source.is_dir():
            LOG.warning("缓存清理[%s]跳过：未找到展台照片目录", trigger)
            if trigger != "manual":
                self._show_tray_message("无法清理缓存", "未找到希沃展台照片目录，请在设置中指定后再试。",
                                        QSystemTrayIcon.MessageIcon.Warning, 7000)
            return None
        try:
            result = cleanup_cache(
                source,
                days=int(cleanup.get("days", 30)),
                dry_run=bool(cleanup.get("dry_run", True)),
                now=now,
                min_age_minutes=int(cleanup.get("min_age_minutes", 60)),
            )
        except Exception as exc:  # noqa: BLE001
            LOG.exception("缓存清理[%s]失败", trigger)
            if trigger != "manual":
                self._show_tray_message("缓存清理失败", f"{exc}\n详情已写入日志。", QSystemTrayIcon.MessageIcon.Warning, 8000)
            return None
        summary = result.summary().replace("\n", "；")
        LOG.info("缓存清理[%s]完成：%s", trigger, summary)
        if show_toast:
            if result.dry_run:
                if result.candidates:
                    self._show_tray_message(
                        "缓存清理试运行",
                        f"发现 {len(result.candidates)} 个超过 {result.days} 天的图片（未删除）。"
                        "如需真实清理，请在设置中关闭“清理试运行”。",
                        QSystemTrayIcon.MessageIcon.Information, 8000,
                    )
            else:
                failed_note = f"，失败 {len(result.failed)} 个（详见日志）" if result.failed else ""
                self._show_tray_message(
                    "缓存清理完成",
                    f"已删除 {len(result.deleted)} 个过期图片{failed_note}。",
                    QSystemTrayIcon.MessageIcon.Warning if result.failed else QSystemTrayIcon.MessageIcon.Information,
                    8000,
                )
        return result

    def manual_cleanup_from_tray(self) -> None:
        """托盘“立即清理缓存…”：按当前配置执行并展示完整清单。"""
        result = self._run_cleanup("manual", show_toast=False)
        if result is None:
            QMessageBox.warning(
                self._dialog if self._dialog and self._dialog.isVisible() else None,
                "无法清理缓存",
                "未找到希沃展台照片目录，或目录不可访问。请在设置中指定目录后再试。",
            )
            return
        summary, lines, note = format_cleanup_report(result)
        ResultListDialog(
            "缓存清理结果（试运行）" if result.dry_run else "缓存清理结果",
            summary, lines, note=note,
            parent=self._dialog if self._dialog and self._dialog.isVisible() else None,
        ).exec()

    # ================================================================== 展台照片监控与归档
    def _resolve_source_dir(self) -> Path | None:
        configured = str(self.config.get("archive", {}).get("source_dir", "")).strip()
        if configured:
            return Path(configured).expanduser()
        for candidate in paths.default_weixiao_candidates():
            try:
                if candidate.is_dir():
                    return candidate
            except OSError:
                continue
        return None

    def _courses(self) -> list[Course]:
        result: list[Course] = []
        for item in self.config.get("courses", []):
            try:
                result.append(Course.from_dict(item))
            except Exception as exc:  # noqa: BLE001
                LOG.warning("忽略无效课程配置：%s", exc)
        return result

    def _monitor_settings_changed(self, old: dict[str, Any], new: dict[str, Any]) -> bool:
        old_archive, new_archive = old.get("archive", {}), new.get("archive", {})
        if bool(old_archive.get("watch_enabled", True)) != bool(new_archive.get("watch_enabled", True)):
            return True
        if int(old_archive.get("delay_ms", 1500)) != int(new_archive.get("delay_ms", 1500)):
            return True
        old_source = str(old_archive.get("source_dir", "")).strip()
        new_source = str(new_archive.get("source_dir", "")).strip()
        if old_source != new_source:
            return True
        # 都留空时自动探测结果可能随环境变化，也按当前结果重启一次
        return not old_source and not new_source

    def _start_photo_monitor(self, notify_missing: bool = True) -> None:
        self._stop_photo_monitor()
        archive = self.config["archive"]
        if not archive.get("watch_enabled", True):
            LOG.info("展台目录监控已关闭")
            return
        source = self._resolve_source_dir()
        if source is None:
            LOG.warning("未找到希沃展台照片目录，监控未启动")
            if notify_missing:
                self._show_tray_message(
                    "未找到展台照片目录",
                    "已检查 D:\\EasiCameraPhoto、C:\\EasiCameraPhoto、图片\\展台照片。"
                    "请在设置中手动指定目录；指定前不会自动归档。",
                    QSystemTrayIcon.MessageIcon.Warning, 8000,
                )
            return
        if not source.is_dir():
            LOG.warning("展台照片目录不存在或不可访问：%s", source)
            if notify_missing:
                self._show_tray_message(
                    "展台照片目录不可用",
                    f"目录不存在或无法访问：{source}\n请在设置中检查路径。",
                    QSystemTrayIcon.MessageIcon.Warning, 8000,
                )
            return
        try:
            monitor = PhotoDirectoryMonitor(
                source,
                debounce_ms=int(archive.get("delay_ms", 1500)),
                poll_interval_ms=2000,
                use_watchdog=True,
                parent=self,
            )
            monitor.image_detected.connect(self._on_new_photo)
            monitor.monitor_error.connect(self._on_monitor_error)
            monitor.watchdog_active_changed.connect(self._on_watchdog_changed)
            monitor.start()
        except Exception as exc:  # noqa: BLE001
            LOG.exception("启动展台目录监控失败：%s", source)
            self._monitor = None
            if notify_missing:
                self._show_tray_message("展台监控启动失败", f"{exc}\n详情已写入日志。",
                                        QSystemTrayIcon.MessageIcon.Warning, 8000)
            return
        self._monitor = monitor
        self._monitor_dir = source
        LOG.info("展台目录监控已启动：%s（%s，延迟 %d ms）",
                 source, "watchdog" if monitor.watchdog_active else "轮询兜底", int(archive.get("delay_ms", 1500)))

    def _stop_photo_monitor(self) -> None:
        monitor, self._monitor = self._monitor, None
        self._monitor_dir = None
        if monitor is not None:
            try:
                monitor.stop()
                monitor.deleteLater()
            except Exception:  # noqa: BLE001
                LOG.exception("停止展台目录监控时出错")

    def _on_watchdog_changed(self, active: bool) -> None:
        LOG.info("展台目录监控模式：%s", "watchdog" if active else "定时轮询兜底")

    def _on_monitor_error(self, message: str) -> None:
        LOG.warning("展台目录监控提示：%s", message)
        self._show_tray_message("展台监控提示", message, QSystemTrayIcon.MessageIcon.Warning, 7000)

    def _on_new_photo(self, path: str) -> None:
        try:
            archive = self.config["archive"]
            archive_root = resolve_archive_root(self.config)
            # 配置被手工改坏时的运行时保护：归档目录绝不能位于被监控的展台目录内部
            if self._monitor_dir is not None:
                try:
                    source_res = self._monitor_dir.resolve(strict=False)
                    archive_res = archive_root.resolve(strict=False)
                    if archive_res == source_res or archive_res.is_relative_to(source_res):
                        LOG.error("归档根目录位于展台照片目录内部（%s），拒绝归档以避免循环监控", archive_root)
                        self._show_tray_message(
                            "归档路径无效",
                            "归档根目录不能位于展台照片目录内部，请在设置中修改归档根目录。",
                            QSystemTrayIcon.MessageIcon.Warning, 8000,
                        )
                        return
                except OSError:
                    pass
            archiver = PhotoArchiver(
                self._courses(),
                archive_root,
                dry_run=bool(archive.get("dry_run", True)),
            )
            result = archiver.archive_file(path)
            if result.status == "error":
                self._show_tray_message(
                    "照片归档失败",
                    f"{Path(path).name}：{result.message}\n该文件仍保留在展台目录，详情见日志。",
                    QSystemTrayIcon.MessageIcon.Warning, 7000,
                )
            elif result.status == "moved" and self._monitor is not None:
                # 移动后文件离开监控目录，轮询会自动清理已知状态；这里无需额外操作
                pass
        except Exception:  # noqa: BLE001
            LOG.exception("处理新照片失败：%s", path)
            self._show_tray_message("照片归档失败", f"处理 {Path(path).name} 时发生未预期错误，详情见日志。",
                                    QSystemTrayIcon.MessageIcon.Warning, 7000)

    # ================================================================== 课表重新加载
    def reload_schedule(self) -> None:
        schedule = self.config["schedule"]
        source_text = str(schedule.get("source_path", "")).strip()
        if not source_text:
            self.overlay.update_config(self.config)
            self._show_tray_message("课表已刷新", "当前课表为手动编辑，显示已按最新配置刷新。",
                                    QSystemTrayIcon.MessageIcon.Information, 4000)
            return
        source = Path(source_text)
        if not source.is_file():
            LOG.warning("重新加载课表失败：文件不存在 %s", source)
            QMessageBox.warning(
                self._dialog if self._dialog and self._dialog.isVisible() else None,
                "重新加载课表失败",
                f"课表文件不存在：\n{source}\n\n已保存的课表仍可继续使用；如需更新，请在设置中重新导入。",
            )
            return
        existing_periods: list[PeriodTime] = []
        for item in self.config.get("periods", []):
            try:
                existing_periods.append(PeriodTime.from_dict(item))
            except Exception:  # noqa: BLE001
                continue
        kind = str(schedule.get("source_type", "")).strip() or None
        try:
            data = load_schedule_file(source, existing_periods, kind)
        except ImportFailure as exc:
            LOG.warning("重新加载课表失败：%s（%s）", source, exc.full_message().replace("\n", " "))
            box = QMessageBox(
                self._dialog if self._dialog and self._dialog.isVisible() else None,
            )
            box.setWindowTitle("重新加载课表失败")
            box.setIcon(QMessageBox.Icon.Warning)
            box.setText(f"文件：{source}\n\n{exc.message}")
            if exc.details:
                box.setDetailedText("\n".join(exc.details[:50]))
            box.exec()
            return
        except Exception as exc:  # noqa: BLE001
            LOG.exception("重新加载课表发生未预期错误：%s", source)
            QMessageBox.warning(
                self._dialog if self._dialog and self._dialog.isVisible() else None,
                "重新加载课表失败", f"文件：{source}\n\n发生未预期错误：{exc}",
            )
            return

        self.config["periods"] = [p.to_dict() for p in data.period_list()]
        self.config["courses"] = [course.to_dict() for course in data.courses]
        self.config["schedule"]["last_import"] = datetime.now().isoformat(timespec="seconds")
        self._save_config_quietly(show_error=True)
        self.overlay.update_config(self.config)
        self._update_tray_tooltip()
        if self._dialog is not None and self._dialog.isVisible():
            self._dialog.reload(self.config, self._task_status_text)
        LOG.info("课表已重新加载：%s，课程 %d 门，跳过 %d 条", source, len(data.courses), len(data.errors))

        if data.errors or data.warnings:
            box = QMessageBox(self._dialog if self._dialog and self._dialog.isVisible() else None)
            box.setWindowTitle("课表已重新加载（有跳过项）")
            box.setIcon(QMessageBox.Icon.Warning)
            box.setText(f"已重新加载 {len(data.courses)} 门课程，跳过 {len(data.errors)} 条无效记录。")
            details = list(data.errors[:50])
            if data.warnings:
                details += [""] + data.warnings[:50]
            box.setDetailedText("\n".join(details))
            box.exec()
        self._show_tray_message("课表已重新加载", f"已从《{source.name}》加载 {len(data.courses)} 门课程。",
                                QSystemTrayIcon.MessageIcon.Information, 4000)

    # ================================================================== U 盘与导出
    def _start_usb_monitor(self) -> None:
        if self._usb_monitor is None:
            self._usb_monitor = UsbMonitor(interval_ms=2000, parent=self)
            self._usb_monitor.usb_inserted.connect(self._on_usb_inserted)
            self._usb_monitor.usb_removed.connect(self._on_usb_removed)
        self._usb_monitor.start()

    def _on_usb_removed(self, root: str) -> None:
        LOG.info("U 盘已移除：%s", root)

    def _on_usb_inserted(self, root: str, label: str) -> None:
        if self._shutting_down or self._usb_prompt_open:
            return
        self._usb_prompt_open = True
        parent = self._dialog if self._dialog is not None and self._dialog.isVisible() else None
        try:
            box = QMessageBox(parent)
            box.setWindowTitle("检测到 U 盘")
            box.setIcon(QMessageBox.Icon.Information)
            box.setText(
                f"检测到可移动磁盘：{label or 'U 盘'}（{root}）\n\n"
                "是否在 U 盘中创建导出文件夹，并按“日期 + 课程”导入已归档的展台照片？"
            )
            export_button = box.addButton("选择课程并导出", QMessageBox.ButtonRole.AcceptRole)
            skip_button = box.addButton("暂不导出", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(export_button)
            box.setEscapeButton(skip_button)
            box.exec()
            if box.clickedButton() is export_button and not self._shutting_down:
                self.export_to_usb(default_drive_root=root)
        finally:
            self._usb_prompt_open = False

    def export_to_usb(self, default_drive_root: str = "") -> None:
        drives = self._usb_monitor.drives() if self._usb_monitor is not None else list_removable_drives()
        parent = self._dialog if self._dialog is not None and self._dialog.isVisible() else None
        if not drives:
            QMessageBox.information(
                parent, "未检测到 U 盘",
                "当前没有检测到可移动磁盘。\n请插入 U 盘，稍等 2 秒后重试；也可以直接使用插盘时自动弹出的导出询问。",
            )
            return
        try:
            courses = self._courses()
            dialog = USBExportDialog(
                resolve_archive_root(self.config),
                courses,
                drives,
                default_drive_root=default_drive_root or drives[0].root,
                parent=parent,
            )
            dialog.exec()
        except Exception as exc:  # noqa: BLE001
            LOG.exception("打开 U 盘导出窗口失败")
            QMessageBox.warning(parent, "导出照片失败", f"无法打开导出窗口：{exc}")

    # ================================================================== 退出
    def quit_app(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        LOG.info("用户请求退出 573Helper；关机任务保留在 Windows 任务计划程序中")
        self._save_config_quietly()
        self._shutdown_services()
        if self._tray is not None:
            self._tray.hide()
        self.overlay.hide_overlay()
        self.app.quit()

    def _shutdown_services(self) -> None:
        self._tick_timer.stop()
        self._minute_timer.stop()
        self._stop_photo_monitor()
        if self._usb_monitor is not None:
            self._usb_monitor.stop()
        if self._dialog is not None:
            self._dialog.hide()
        # 退出时把当前配置（含悬浮窗显隐、提醒/清理日期）保存到磁盘
        try:
            self.config = save_config(self.config, self.config_path)
        except OSError as exc:
            LOG.error("退出时保存配置失败：%s", exc)

    def on_about_to_quit(self) -> None:
        if not self._shutting_down:
            self._shutting_down = True
            self._save_config_quietly()
            self._shutdown_services()


__all__ = ["AppController"]

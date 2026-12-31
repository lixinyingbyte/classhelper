"""Windows 任务计划程序封装：注册、更新和删除每日关机任务。

每个关机时间对应一个独立任务：``573Helper_Shutdown_HHMM``，动作固定为::

    shutdown.exe /s /f /t 60

任务由系统计划程序执行，因此软件退出后仍然生效；只有计划表变化时才由软件同步删除旧任务。
非 Windows 平台（例如开发机跑单元测试）不支持，会返回明确错误。
"""

from __future__ import annotations

import csv
import io
import logging
import re
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Callable, Mapping

from .parsing import parse_time

LOG = logging.getLogger("helper573.task_scheduler")
TASK_PREFIX = "573Helper_Shutdown_"
SHUTDOWN_COMMAND = "shutdown.exe /s /f /t 60"
_TASK_NAME_RE = re.compile(r"^573Helper_Shutdown_(\d{2})(\d{2})$")

Runner = Callable[[list[str]], "tuple[int, str]"]


class TaskSchedulerError(RuntimeError):
    """任务计划程序不可用或调用失败。"""


@dataclass
class TaskSyncResult:
    desired_plan: dict[str, str] = field(default_factory=dict)
    ensured: list[str] = field(default_factory=list)  # 已创建/更新的时间 HH:MM
    removed: list[str] = field(default_factory=list)  # 已删除的旧时间 HH:MM 或任务名
    failed: list[str] = field(default_factory=list)   # 人类可读的失败原因
    removed_names: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failed

    def summary(self) -> str:
        if self.ok:
            times = "、".join(sorted(self.desired_plan)) or "无"
            return f"关机任务已同步：{times}"
        return "关机任务同步存在失败：\n" + "\n".join(f"• {item}" for item in self.failed)


def task_name_for(hhmm: str) -> str:
    hour, minute = parse_time(hhmm).split(":")
    return f"{TASK_PREFIX}{hour}{minute}"


def task_time_from_name(name: str) -> str | None:
    clean = name.strip().lstrip("\\")
    match = _TASK_NAME_RE.match(clean)
    return f"{match.group(1)}:{match.group(2)}" if match else None


def _decode_console(data: bytes | None) -> str:
    if not data:
        return ""
    for encoding in ("oem", "mbcs", "utf-8"):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


class ShutdownTaskManager:
    """通过 ``schtasks.exe`` 管理本软件的每日关机任务。"""

    def __init__(self, platform: str | None = None, runner: Runner | None = None) -> None:
        self._platform = platform or sys.platform
        self._runner = runner

    # ------------------------------------------------------------------ 运行
    def _default_runner(self, args: list[str]) -> tuple[int, str]:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            completed = subprocess.run(
                args,
                capture_output=True,
                timeout=30,
                creationflags=flags,
                check=False,
            )
        except FileNotFoundError as exc:
            raise TaskSchedulerError("找不到 schtasks.exe，无法使用 Windows 任务计划程序") from exc
        except PermissionError as exc:
            raise TaskSchedulerError(f"没有权限运行 schtasks.exe：{exc}") from exc
        except OSError as exc:
            raise TaskSchedulerError(f"无法运行 schtasks.exe：{exc}") from exc
        except subprocess.TimeoutExpired as exc:
            raise TaskSchedulerError("调用 schtasks.exe 超时（30 秒）") from exc
        output = _decode_console(completed.stdout).strip()
        error = _decode_console(completed.stderr).strip()
        text = "\n".join(part for part in (output, error) if part)
        return completed.returncode, text

    def _run(self, args: list[str]) -> tuple[int, str]:
        if self._platform != "win32":
            raise TaskSchedulerError("当前系统不是 Windows，无法使用任务计划程序")
        runner = self._runner or self._default_runner
        try:
            return runner(args)
        except TaskSchedulerError:
            raise
        except Exception as exc:  # noqa: BLE001 - 统一转成可展示的错误，避免同步流程崩溃
            raise TaskSchedulerError(f"调用 schtasks.exe 失败：{exc}") from exc

    def _require_windows(self) -> None:
        if self._platform != "win32":
            raise TaskSchedulerError("当前系统不是 Windows，无法使用任务计划程序")

    # ------------------------------------------------------------------ 查询
    def list_managed_tasks(self) -> set[str]:
        """返回系统中所有以 ``573Helper_Shutdown_`` 开头的任务名。"""
        self._require_windows()
        rc, output = self._run(["schtasks", "/Query", "/FO", "CSV", "/NH"])
        if rc != 0:
            raise TaskSchedulerError(f"查询现有计划任务失败：{output or f'退出码 {rc}'}")
        names: set[str] = set()
        try:
            reader = csv.reader(io.StringIO(output))
            for row in reader:
                if not row:
                    continue
                name = row[0].strip().lstrip("\\")
                if name.startswith(TASK_PREFIX):
                    names.add(name)
        except csv.Error as exc:
            raise TaskSchedulerError(f"解析计划任务列表失败：{exc}（输出：{output[:200]}）") from exc
        return names

    # ------------------------------------------------------------------ 同步
    def sync(self, plan: Mapping[str, str]) -> TaskSyncResult:
        """让系统任务与 ``plan``（``{"HH:MM": "原因"}``）保持一致。

        永远不抛出 schtasks 异常：逐项错误收集到 ``failed``，便于界面一次性提示。
        """
        result = TaskSyncResult()
        try:
            self._require_windows()
        except TaskSchedulerError as exc:
            result.failed.append(str(exc))
            return result

        normalized: dict[str, str] = {}
        for raw_time, reason in plan.items():
            try:
                normalized[parse_time(raw_time)] = str(reason or "每日定时关机")
            except Exception as exc:  # noqa: BLE001
                result.failed.append(f"无效的关机时间 {raw_time!r}：{exc}")
        result.desired_plan = normalized
        desired_names = {task_name_for(t): t for t in normalized}

        try:
            existing = self.list_managed_tasks()
        except TaskSchedulerError as exc:
            result.failed.append(str(exc))
            LOG.error("%s", exc)
            return result

        # 创建/更新：/F 保证计划时间、命令与描述始终与配置一致
        for name, hhmm in sorted(desired_names.items(), key=lambda pair: pair[1]):
            args = [
                "schtasks", "/Create",
                "/TN", name,
                "/TR", SHUTDOWN_COMMAND,
                "/SC", "DAILY",
                "/ST", hhmm,
                "/F",
            ]
            try:
                rc, output = self._run(args)
            except TaskSchedulerError as exc:
                result.failed.append(f"{hhmm}：{exc}")
                LOG.error("注册关机任务 %s 失败：%s", name, exc)
                continue
            if rc == 0:
                result.ensured.append(hhmm)
                LOG.info("已注册/更新关机任务 %s（每天 %s，命令：%s）", name, hhmm, SHUTDOWN_COMMAND)
            else:
                message = output or f"schtasks 退出码 {rc}"
                result.failed.append(f"{hhmm}：注册任务失败（{message}）")
                LOG.error("注册关机任务 %s 失败：%s", name, message)

        # 删除配置里已不存在的旧任务（例如关闭了定时关机，或修改了时间）
        for name in sorted(existing - set(desired_names)):
            try:
                rc, output = self._run(["schtasks", "/Delete", "/TN", name, "/F"])
            except TaskSchedulerError as exc:
                result.failed.append(f"删除旧任务 {name} 失败：{exc}")
                LOG.error("删除旧关机任务 %s 失败：%s", name, exc)
                continue
            if rc == 0:
                result.removed_names.append(name)
                result.removed.append(task_time_from_name(name) or name)
                LOG.info("已删除不再需要的关机任务：%s", name)
            else:
                message = output or f"schtasks 退出码 {rc}"
                result.failed.append(f"删除旧任务 {name} 失败（{message}）")
                LOG.error("删除旧关机任务 %s 失败：%s", name, message)
        return result


__all__ = [
    "SHUTDOWN_COMMAND",
    "TASK_PREFIX",
    "ShutdownTaskManager",
    "TaskSchedulerError",
    "TaskSyncResult",
    "task_name_for",
    "task_time_from_name",
]

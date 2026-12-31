"""关机任务同步逻辑测试（用内存模拟的 schtasks，不触碰真实系统任务）。"""

from __future__ import annotations

import csv
import io

from app.task_scheduler import (
    SHUTDOWN_COMMAND,
    ShutdownTaskManager,
    task_name_for,
    task_time_from_name,
)


class FakeSchtasks:
    def __init__(self) -> None:
        self.tasks: set[str] = set()
        self.calls: list[list[str]] = []
        self.fail_create: set[str] = set()
        self.fail_delete: set[str] = set()
        self.fail_query = False

    def __call__(self, args: list[str]) -> tuple[int, str]:
        self.calls.append(list(args))
        if args[1] == "/Query":
            if self.fail_query:
                return 1, "ERROR: Access is denied."
            buffer = io.StringIO()
            writer = csv.writer(buffer, quoting=csv.QUOTE_ALL)
            for name in sorted(self.tasks):
                writer.writerow([f"\\{name}", "N/A", "Ready", "Daily"])
            # 加入一个不属于本软件的任务，确认不会被误删
            writer.writerow(["\\SomeoneElseTask", "N/A", "Ready", "Daily"])
            return 0, buffer.getvalue()
        name = args[args.index("/TN") + 1]
        if args[1] == "/Create":
            if name in self.fail_create:
                return 1, "ERROR: Access is denied."
            assert args[args.index("/TR") + 1] == SHUTDOWN_COMMAND
            assert args[args.index("/SC") + 1] == "DAILY"
            self.tasks.add(name)
            return 0, f"SUCCESS: The scheduled task \"{name}\" has successfully been created."
        if args[1] == "/Delete":
            if name in self.fail_delete:
                return 1, "ERROR: The task cannot be deleted."
            self.tasks.discard(name)
            return 0, "SUCCESS: The scheduled task was successfully deleted."
        raise AssertionError(f"unexpected args: {args}")


def test_task_name_helpers():
    assert task_name_for("10:00") == "573Helper_Shutdown_1000"
    assert task_name_for("7:05") == "573Helper_Shutdown_0705"
    assert task_time_from_name("\\573Helper_Shutdown_2100") == "21:00"
    assert task_time_from_name("573Helper_Shutdown_1060") == "10:60"
    assert task_time_from_name("Other") is None


def test_sync_creates_updates_and_removes_only_managed_tasks():
    fake = FakeSchtasks()
    fake.tasks.add("573Helper_Shutdown_0730")     # 上一次运行遗留的旧时间
    fake.tasks.add("SomeoneElseTask")
    manager = ShutdownTaskManager(platform="win32", runner=fake)

    plan = {"10:00": "跑操提醒后关机", "12:00": "每日定时关机", "21:00": "每日定时关机"}
    result = manager.sync(plan)
    assert result.ok and result.ensured == ["10:00", "12:00", "21:00"]
    assert result.removed_names == ["573Helper_Shutdown_0730"]
    assert fake.tasks == {
        "573Helper_Shutdown_1000", "573Helper_Shutdown_1200", "573Helper_Shutdown_2100",
        "SomeoneElseTask",
    }
    creates = [c for c in fake.calls if c[1] == "/Create"]
    assert all(c[c.index("/ST") + 1] in ("10:00", "12:00", "21:00") for c in creates)

    # 关闭定时关机后只剩 10:00 跑操关机
    result = manager.sync({"10:00": "跑操提醒后关机"})
    assert result.ok and result.ensured == ["10:00"]
    assert sorted(result.removed) == ["12:00", "21:00"]
    assert fake.tasks == {"573Helper_Shutdown_1000", "SomeoneElseTask"}

    # 全部关闭：删除所有本软件任务，绝不动其他任务
    result = manager.sync({})
    assert result.ok and result.ensured == []
    assert fake.tasks == {"SomeoneElseTask"}


def test_sync_reports_create_and_delete_failures_and_continues():
    fake = FakeSchtasks()
    fake.tasks.add("573Helper_Shutdown_0700")
    fake.fail_create.add("573Helper_Shutdown_1200")
    fake.fail_delete.add("573Helper_Shutdown_0700")
    manager = ShutdownTaskManager(platform="win32", runner=fake)
    result = manager.sync({"10:00": "跑操", "12:00": "中午", "21:00": "晚上"})
    assert not result.ok
    assert result.ensured == ["10:00", "21:00"]
    assert any("12:00" in item and "Access is denied" in item for item in result.failed)
    assert any("573Helper_Shutdown_0700" in item for item in result.failed)
    assert "573Helper_Shutdown_1000" in fake.tasks and "573Helper_Shutdown_2100" in fake.tasks
    assert "失败" in result.summary()


def test_sync_query_failure_is_reported():
    fake = FakeSchtasks()
    fake.fail_query = True
    manager = ShutdownTaskManager(platform="win32", runner=fake)
    result = manager.sync({"10:00": "跑操"})
    assert not result.ok
    assert any("查询" in item for item in result.failed)
    assert not any(c[1] == "/Create" for c in fake.calls)


def test_sync_non_windows_returns_clear_error():
    result = ShutdownTaskManager(platform="linux").sync({"10:00": "跑操"})
    assert not result.ok
    assert "不是 Windows" in result.failed[0]


def test_invalid_plan_time_reported():
    fake = FakeSchtasks()
    manager = ShutdownTaskManager(platform="win32", runner=fake)
    result = manager.sync({"25:99": "坏时间", "10:00": "跑操"})
    assert result.ensured == ["10:00"]
    assert any("25:99" in item for item in result.failed)


def test_sync_never_raises_when_runner_raises_oserror():
    """被安全软件拦截或权限受限时，runner 可能直接抛 OSError，同步必须返回失败而不是崩溃。"""

    def blocked(args: list[str]) -> tuple[int, str]:
        raise PermissionError("Access is denied")

    manager = ShutdownTaskManager(platform="win32", runner=blocked)
    result = manager.sync({"10:00": "跑操"})
    assert not result.ok
    assert any("Access is denied" in item for item in result.failed)
    assert "失败" in result.summary()

"""端到端冒烟脚本：真实启动 ``main.py``，验证常驻运行的关键路径。

与单元测试（offscreen 离屏平台）不同，这里使用真实的 Windows 平台插件，
在临时数据目录中启动一份独立实例，依次验证：

1. 进程正常启动并保持运行，日志写入临时数据目录；
2. 悬浮窗作为置顶、不进任务栏（WS_EX_TOOLWINDOW + WS_EX_TOPMOST）的窗口出现；
3. 希沃展台目录中新写入的照片被监控到，并按当天课程归档（真实移动文件）；
4. 发送退出消息后进程正常结束，配置仍完整可读。

安全说明：临时配置里关闭了跑操关机与定时关机，**不会**注册任何关机任务；
若系统策略阻止调用 schtasks.exe，软件只提示失败并继续运行（本身也是容错验证）。

用法::

    python scripts/smoke_e2e.py
"""

from __future__ import annotations

import argparse
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import default_config, load_config, save_config  # noqa: E402
from app.importers.exam_import import load_exam_file  # noqa: E402
from app.importers.schedule_import import load_schedule_file  # noqa: E402

GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WM_QUIT = 0x0012


def _prepare_workspace(base: Path) -> dict[str, Path]:
    """在临时目录里准备配置、模拟展台目录和归档目录。"""
    schedule = load_schedule_file(ROOT / "examples" / "课程表_明细.xlsx")
    exams = load_exam_file(ROOT / "examples" / "考试.csv")

    cfg = default_config()
    cfg["courses"] = [course.to_dict() for course in schedule.courses]
    cfg["periods"] = [p.to_dict() for p in sorted(schedule.periods.values(), key=lambda item: item.period)]
    cfg["exams"] = [exam.to_dict() for exam in exams.exams]
    # 冒烟不触碰真实关机任务，也不弹跑操提醒
    cfg["running"].update({"enabled": False, "shutdown": False, "sound": False})
    cfg["shutdown"]["enabled"] = False
    cfg["cleanup"].update({"enabled": False, "dry_run": True})

    source = base / "EasiCameraPhoto"
    archive = base / "展台归档"
    source.mkdir(parents=True, exist_ok=True)
    archive.mkdir(parents=True, exist_ok=True)
    cfg["archive"].update(
        {
            "source_dir": str(source),
            "archive_dir": str(archive),
            "dry_run": False,
            "watch_enabled": True,
            "delay_ms": 1200,
        }
    )
    config_path = base / "config.json"
    save_config(cfg, config_path)
    return {
        "config": config_path,
        "source": source,
        "archive": archive,
        "logs": base / "logs",
        "course_count": len(schedule.courses),
    }


def _process_image(pid: int) -> str | None:
    """返回进程可执行文件的规范化路径（用于识别 PyInstaller 单文件 exe 的子进程）。"""
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    ]
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        buffer = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return os.path.normcase(os.path.abspath(buffer.value))
        return None
    finally:
        kernel32.CloseHandle(handle)


def _visible_windows(pid: int | None = None, exe: str | None = None) -> list[dict[str, object]]:
    """枚举指定进程（或指定 exe 路径的进程）的可见顶层窗口及其扩展样式。"""
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    windows: list[dict[str, object]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if exe is not None:
            matched = _process_image(owner.value) == exe
        else:
            matched = owner.value == pid
        if matched and user32.IsWindowVisible(hwnd):
            style = int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            windows.append(
                {
                    "hwnd": hwnd,
                    "thread": user32.GetWindowThreadProcessId(hwnd, None),
                    "exstyle": style,
                    "width": rect.right - rect.left,
                    "height": rect.bottom - rect.top,
                }
            )
        return True

    user32.EnumWindows(callback, 0)
    return windows


def _wait(predicate, timeout: float, interval: float = 0.3) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def _read_lenient(path: Path) -> str:
    """读取被重定向的标准输出/错误：Python 进程按 UTF-8，打包后的 GUI 进程可能按系统 ANSI 编码。"""
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    for encoding in ("utf-8", "gb18030"):
        try:
            return data.decode(encoding).strip()
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace").strip()


def _write_photo(source: Path, name: str) -> Path:
    """写一张真实的小 JPEG 照片。"""
    from PIL import Image

    path = source / name
    Image.new("RGB", (96, 72), (86, 148, 214)).save(path, "JPEG")
    return path


def main() -> int:
    if os.name != "nt":
        print("该冒烟脚本仅在 Windows 上运行。")
        return 1

    parser = argparse.ArgumentParser(description="573Helper 端到端冒烟脚本")
    parser.add_argument("--exe", help="指定打包好的 573Helper.exe，用它代替 python main.py 进行冒烟")
    args = parser.parse_args()
    exe = os.path.normcase(os.path.abspath(args.exe)) if args.exe else None
    if exe and not Path(exe).is_file():
        print(f"找不到指定的 exe：{args.exe}")
        return 1

    base = Path(tempfile.mkdtemp(prefix="573helper-smoke-"))
    paths = _prepare_workspace(base)
    stdout_path = base / "stdout.log"
    stderr_path = base / "stderr.log"
    problems: list[str] = []
    proc: subprocess.Popen[bytes] | None = None
    try:
        env = os.environ.copy()
        env.pop("QT_QPA_PLATFORM", None)
        env["PYTHONIOENCODING"] = "utf-8"
        command = [exe, "--data-dir", str(base)] if exe else [sys.executable, str(ROOT / "main.py"), "--data-dir", str(base)]
        with stdout_path.open("wb") as out, stderr_path.open("wb") as err:
            proc = subprocess.Popen(
                command,
                cwd=str(ROOT),
                env=env,
                stdout=out,
                stderr=err,
            )
            log_file = paths["logs"] / "573Helper.log"

            def log_text() -> str:
                try:
                    return log_file.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    return ""

            # 1. 启动并保持运行（exe 解压启动更慢，留足时间）
            if not _wait(lambda: "573Helper 启动" in log_text(), 30.0):
                problems.append("未在 30 秒内看到启动日志")
            if proc.poll() is not None:
                problems.append(f"进程提前退出，退出码 {proc.returncode}")
            print(f"[1] 进程存活：{proc.poll() is None}；日志：{log_file}")

            # 2. 悬浮窗（置顶 + 不进任务栏 + 不抢焦点）
            def overlay_windows() -> list[dict[str, object]]:
                return [
                    w
                    for w in _visible_windows(proc.pid, exe)
                    if int(w["exstyle"]) & WS_EX_TOOLWINDOW and int(w["exstyle"]) & WS_EX_TOPMOST
                ]

            if _wait(lambda: bool(overlay_windows()), 8.0):
                win = overlay_windows()[0]
                exstyle = int(win["exstyle"])
                print(
                    f"[2] 悬浮窗：{win['width']}x{win['height']}，"
                    f"置顶={bool(exstyle & WS_EX_TOPMOST)}，"
                    f"不进任务栏={bool(exstyle & WS_EX_TOOLWINDOW)}，"
                    f"不抢焦点={bool(exstyle & WS_EX_NOACTIVATE)}"
                )
                if not exstyle & WS_EX_NOACTIVATE:
                    problems.append("悬浮窗缺少 WS_EX_NOACTIVATE 样式")
            else:
                problems.append("未找到置顶的悬浮窗窗口")
                print("[2] 悬浮窗：未找到")

            # 3. 照片监控 -> 按课程归档（真实移动）
            # 必须先等监控启动完成（启动快照里已有的照片按设计不会处理）
            if not _wait(lambda: "展台目录监控已启动" in log_text(), 15.0):
                problems.append("未在 15 秒内看到展台监控启动日志")
            time.sleep(0.5)
            now = datetime.now()
            prefix = "IMG_" if now.hour < 12 else "photo_"
            photo = _write_photo(paths["source"], f"{prefix}{now:%Y%m%d_%H%M%S}.jpg")

            def archived_targets() -> list[Path]:
                return [p for p in paths["archive"].rglob(photo.name) if p.is_file()]

            if _wait(lambda: bool(archived_targets()), 25.0):
                target = archived_targets()[0]
                relative = target.relative_to(paths["archive"]).as_posix()
                moved = not photo.exists()
                print(f"[3] 照片已归档：{relative}；源文件已移走={moved}")
                if not moved:
                    problems.append("归档后源文件仍存在")
            else:
                problems.append("25 秒内未看到照片归档")
                source_left = sorted(p.name for p in paths["source"].iterdir())
                archive_left = [p.as_posix() for p in paths["archive"].rglob("*") if p.is_file()]
                print(f"[3] 照片未归档；源目录：{source_left}；归档目录：{archive_left}")

            # 4. 发送 WM_QUIT 让主循环正常退出（触发退出保存）
            thread_ids = {
                int(w["thread"]) for w in _visible_windows(proc.pid, exe) if w["thread"]
            }
            for thread_id in thread_ids:
                ctypes.windll.user32.PostThreadMessageW(thread_id, WM_QUIT, 0, 0)  # type: ignore[attr-defined]
            try:
                proc.wait(timeout=12.0)
                print(f"[4] 进程已正常退出，退出码 {proc.returncode}")
            except subprocess.TimeoutExpired:
                problems.append("发送退出消息后进程 12 秒内未退出")
                proc.terminate()
                try:
                    proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                print("[4] 进程未响应退出消息，已强制结束")
        proc = None

        # 配置仍可读取且内容完整
        saved = load_config(paths["config"])
        expected = int(paths["course_count"])
        if len(saved["courses"]) != expected:
            problems.append(f"退出后配置中的课程数量 {len(saved['courses'])} 与导入结果 {expected} 不一致")
        if not saved["exams"]:
            problems.append("退出后配置中考试列表为空")
        print(f"[5] 退出后配置可读：{len(saved['courses'])} 门课，{len(saved['exams'])} 场考试")

        log_text = ""
        log_file = paths["logs"] / "573Helper.log"
        if log_file.exists():
            log_text = log_file.read_text(encoding="utf-8", errors="replace")
        print("---- 运行日志（完整） ----")
        print(log_text.rstrip())
        stderr_text = _read_lenient(stderr_path)
        stdout_text = _read_lenient(stdout_path)
        if stdout_text:
            print("---- 标准输出 ----\n" + stdout_text[-1500:])
        if stderr_text:
            print("---- 标准错误 ----\n" + stderr_text[-1500:])
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill()
        shutil.rmtree(base, ignore_errors=True)

    if problems:
        print("\n冒烟失败：")
        for item in problems:
            print(f"  - {item}")
        return 1
    print("\n冒烟通过：启动、悬浮窗、照片归档、正常退出全部符合预期。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

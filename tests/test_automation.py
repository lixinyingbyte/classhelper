"""阶段四/五自动化测试：照片归档、U 盘导出、缓存清理、目录与 U 盘监控。"""

from __future__ import annotations

import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from app.automation.cache_cleaner import CleanupError, cleanup_cache
from app.automation.directory_monitor import WATCHDOG_AVAILABLE, PhotoDirectoryMonitor
from app.automation.photo_archive import (
    EXPORT_FOLDER_NAME,
    UNMATCHED_COURSE,
    PhotoArchiver,
    available_archive_courses,
    export_archive_to_usb,
    list_archive_photos,
    parse_photo_time,
    sanitize_folder_name,
)
from app.automation.usb_monitor import UsbDrive, UsbMonitor
from app.models import Course
from tests.conftest import wait_until


@pytest.fixture
def courses():
    return [
        Course(4, 3, "物理", "10:10", "10:55"),   # 周四
        Course(4, 4, "化学", "11:05", "11:50"),
        Course(1, 1, "语文/阅读", "08:00", "08:45"),  # 含非法路径字符
    ]


def _write(path: Path, content: bytes = b"fake-jpeg-data") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


# ---------------------------------------------------------------------------
# 文件名时间与课程匹配
# ---------------------------------------------------------------------------

def test_parse_photo_time_from_filename(tmp_path):
    path = _write(tmp_path / "IMG_20270107_103000.jpg")
    when, source = parse_photo_time(path)
    assert (when, source) == (datetime(2027, 1, 7, 10, 30, 0), "filename")


def test_parse_photo_time_falls_back_to_mtime(tmp_path):
    path = _write(tmp_path / "no_timestamp.jpg")
    target = datetime(2027, 1, 7, 11, 20, 0).timestamp()
    os.utime(path, (target, target))
    when, source = parse_photo_time(path)
    assert source == "mtime" and when == datetime(2027, 1, 7, 11, 20, 0)
    # 非法日期（13 月）也回退到 mtime
    invalid = _write(tmp_path / "20271340999999.jpg")
    os.utime(invalid, (target, target))
    assert parse_photo_time(invalid) == (datetime(2027, 1, 7, 11, 20, 0), "mtime")


def test_archive_dry_run_and_real_move(tmp_path, courses):
    source_dir = tmp_path / "EasiCameraPhoto"
    archive_root = tmp_path / "归档"
    photo = _write(source_dir / "20270107_103000.jpg")

    archiver = PhotoArchiver(courses, archive_root, dry_run=True)
    planned = archiver.archive_file(photo)
    assert planned.status == "planned" and planned.ok
    assert planned.course_name == "物理" and planned.dest == archive_root / "2027-01-07" / "物理" / photo.name
    assert photo.exists() and not archive_root.exists()   # dry-run 不产生任何改动

    archiver = PhotoArchiver(courses, archive_root, dry_run=False)
    moved = archiver.archive_file(photo)
    assert moved.status == "moved" and moved.dest.exists()
    assert not photo.exists()
    assert moved.dest.read_bytes() == b"fake-jpeg-data"


def test_archive_boundary_and_nearest_course(tmp_path, courses):
    source = tmp_path / "src"
    archive_root = tmp_path / "out"
    archiver = PhotoArchiver(courses, archive_root, dry_run=False)
    # 10:55 是物理结束时刻（闭区间），仍是物理
    assert archiver.archive_file(_write(source / "20270107_105500.png")).course_name == "物理"
    # 09:00 未上课，离物理（10:10）最近
    assert archiver.archive_file(_write(source / "20270107_090000.jpg")).course_name == "物理"
    # 12:30 最近的是化学
    assert archiver.archive_file(_write(source / "20270107_123000.jpg")).course_name == "化学"
    # 周二没有课 -> 未匹配课程
    unmatched = archiver.archive_file(_write(source / "20270105_103000.jpg"))
    assert unmatched.course_name == UNMATCHED_COURSE
    assert unmatched.dest == archive_root / "2027-01-05" / UNMATCHED_COURSE / "20270105_103000.jpg"


def test_archive_sanitizes_course_folder_and_avoids_overwrite(tmp_path, courses):
    source = tmp_path / "src"
    archive_root = tmp_path / "out"
    archiver = PhotoArchiver(courses, archive_root, dry_run=False)
    # 周一 08:20 语文/阅读 -> 文件夹名把 / 替换为 _
    first = archiver.archive_file(_write(source / "20270104_082000.jpg", b"first"))
    assert first.dest.parent.name == "语文_阅读"
    # 同名文件再次出现：追加 _1，不覆盖
    second = archiver.archive_file(_write(source / "20270104_082000.jpg", b"second"))
    assert second.dest.name == "20270104_082000_1.jpg"
    assert first.dest.read_bytes() == b"first" and second.dest.read_bytes() == b"second"


def test_sanitize_folder_name():
    assert sanitize_folder_name('数学:函数/导数*"') == "数学_函数_导数__"
    assert sanitize_folder_name("   ") == "未命名课程"
    assert sanitize_folder_name("CON") == "_CON"
    assert sanitize_folder_name("a" * 100).__len__() <= 60


def test_archive_non_image_and_missing_file(tmp_path, courses):
    archiver = PhotoArchiver(courses, tmp_path / "out", dry_run=False)
    text = _write(tmp_path / "note.txt")
    assert archiver.archive_file(text).status == "skipped"
    assert archiver.archive_file(tmp_path / "missing.jpg").status == "skipped"


def test_scan_existing(tmp_path, courses):
    source = tmp_path / "cache"
    _write(source / "20270107_103000.jpg")
    _write(source / "20270107_110000.jpg")
    _write(source / "sub" / "20270107_120000.jpg")  # 递归扫描到
    _write(source / "ignore.txt")
    archiver = PhotoArchiver(courses, tmp_path / "out", dry_run=True)
    results = archiver.scan_existing(source)
    assert len(results) == 3 and all(r.status == "planned" for r in results)
    assert len(list(source.rglob("*.jpg"))) == 3


# ---------------------------------------------------------------------------
# U 盘导出
# ---------------------------------------------------------------------------

def test_export_archive_to_usb(tmp_path, courses):
    archive_root = tmp_path / "归档"
    usb = tmp_path / "USB"
    usb.mkdir()
    source = archive_root / "2027-01-07" / "物理"
    _write(source / "a.jpg", b"AAA")
    _write(source / "b.jpg", b"BBB")
    _write(source / "note.txt", b"not image")

    assert available_archive_courses(archive_root, date(2027, 1, 7)) == ["物理"]
    assert [p.name for p in list_archive_photos(archive_root, date(2027, 1, 7), "物理")] == ["a.jpg", "b.jpg"]

    result = export_archive_to_usb(archive_root, usb, date(2027, 1, 7), "物理")
    dest = usb / EXPORT_FOLDER_NAME / "2027-01-07" / "物理"
    assert result.ok and result.dest_dir == dest
    assert sorted(p.name for p in dest.iterdir()) == ["a.jpg", "b.jpg"]
    assert (dest / "a.jpg").read_bytes() == b"AAA"

    # 再次导出同名文件不覆盖，生成 _1
    again = export_archive_to_usb(archive_root, usb, date(2027, 1, 7), "物理")
    assert again.ok and sorted(p.name for p in dest.iterdir()) == ["a.jpg", "a_1.jpg", "b.jpg", "b_1.jpg"]


def test_export_errors(tmp_path):
    archive_root = tmp_path / "归档"
    _write(archive_root / "2027-01-07" / "物理" / "a.jpg")
    with pytest.raises(FileNotFoundError):
        export_archive_to_usb(archive_root, tmp_path, date(2027, 1, 8), "物理")
    with pytest.raises(OSError):
        export_archive_to_usb(archive_root, tmp_path / "no-such-usb", date(2027, 1, 7), "物理")


# ---------------------------------------------------------------------------
# 缓存清理
# ---------------------------------------------------------------------------

def _set_age(path: Path, now: datetime, **kwargs) -> None:
    stamp = (now - timedelta(**kwargs)).timestamp()
    os.utime(path, (stamp, stamp))


def test_cleanup_dry_run_and_real(tmp_path):
    cache = tmp_path / "EasiCameraPhoto"
    now = datetime(2026, 12, 31, 12, 0, 0)
    old = _write(cache / "old.jpg")
    old_nested = _write(cache / "2026" / "old.png")
    recent = _write(cache / "recent.jpg")
    old_txt = _write(cache / "old.txt")
    _set_age(old, now, days=40)
    _set_age(old_nested, now, days=31)
    _set_age(recent, now, days=10)
    _set_age(old_txt, now, days=100)

    dry = cleanup_cache(cache, days=30, dry_run=True, now=now)
    assert sorted(p.name for p in dry.candidates) == ["old.jpg", "old.png"]
    assert dry.deleted == [] and old.exists() and old_nested.exists()
    assert dry.skipped_non_image == 1 and dry.skipped_not_old == 1
    assert "试运行" in dry.summary()

    real = cleanup_cache(cache, days=30, dry_run=False, now=now)
    assert sorted(p.name for p in real.deleted) == ["old.jpg", "old.png"]
    assert not old.exists() and not old_nested.exists()
    assert recent.exists() and old_txt.exists()
    assert real.failed == []


def test_cleanup_skips_recently_written_even_if_old_enough(tmp_path):
    cache = tmp_path / "cache"
    now = datetime(2026, 12, 31, 12, 0, 0)
    writing = _write(cache / "writing.jpg")
    _set_age(writing, now, hours=2)  # 比 1 天旧，但仍在 3 小时写入保护期内
    result = cleanup_cache(cache, days=1, dry_run=True, now=now, min_age_minutes=180)
    assert result.candidates == []
    assert result.skipped_recent == 1
    assert writing.exists()


def test_cleanup_continues_after_delete_failure(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    now = datetime(2026, 12, 31, 12, 0, 0)
    a = _write(cache / "a.jpg")
    b = _write(cache / "b.jpg")
    _set_age(a, now, days=50)
    _set_age(b, now, days=50)
    real_unlink = os.unlink

    def fake_unlink(path):
        if Path(path).name == "a.jpg":
            raise PermissionError("file is in use")
        return real_unlink(path)

    monkeypatch.setattr("app.automation.cache_cleaner.os.unlink", fake_unlink)
    result = cleanup_cache(cache, days=30, dry_run=False, now=now)
    assert [p.name for p in result.deleted] == ["b.jpg"]
    assert [p.name for p, _ in result.failed] == ["a.jpg"]
    assert not b.exists() and a.exists()


def test_cleanup_invalid_root(tmp_path):
    with pytest.raises(CleanupError):
        cleanup_cache(tmp_path / "missing")
    file_path = _write(tmp_path / "file.txt")
    with pytest.raises(CleanupError):
        cleanup_cache(file_path)


# ---------------------------------------------------------------------------
# 目录监控（watchdog 优先，轮询兜底）
# ---------------------------------------------------------------------------

def test_polling_monitor_detects_new_image_not_existing(tmp_path, qapp):
    source = tmp_path / "EasiCameraPhoto"
    _write(source / "20270107_090000.jpg", b"existing")
    monitor = PhotoDirectoryMonitor(source, debounce_ms=60, poll_interval_ms=80, use_watchdog=False)
    received: list[str] = []
    monitor.image_detected.connect(received.append)
    monitor.start()
    try:
        assert not monitor.watchdog_active
        qapp.processEvents()
        time.sleep(0.25)
        qapp.processEvents()
        assert received == []  # 启动前已存在的文件不自动处理

        _write(source / "note.txt", b"not an image")
        new_image = _write(source / "20270107_103000.jpg", b"new-photo")
        assert wait_until(lambda: len(received) == 1, 3.0)
        assert Path(received[0]).resolve() == new_image.resolve()

        # 等待写入稳定：创建后立刻追加数据，最终只处理一次且检测时大小已完整
        received.clear()
        partial = source / "20270107_110000.jpg"
        _write(partial, b"a")
        time.sleep(0.03)
        with partial.open("ab") as handle:
            handle.write(b"b" * 100)
        assert wait_until(lambda: len(received) == 1, 3.0)
        time.sleep(0.3)
        qapp.processEvents()
        assert len(received) == 1 and Path(received[0]).stat().st_size == 101
        assert not any("note.txt" in item for item in received)
    finally:
        monitor.stop()


def test_polling_monitor_reprocesses_overwritten_file(tmp_path, qapp):
    source = tmp_path / "cache"
    source.mkdir()
    monitor = PhotoDirectoryMonitor(source, debounce_ms=50, poll_interval_ms=70, use_watchdog=False)
    received: list[str] = []
    monitor.image_detected.connect(received.append)
    monitor.start()
    try:
        target = _write(source / "20270107_103000.jpg", b"v1")
        assert wait_until(lambda: len(received) == 1, 3.0)
        time.sleep(0.05)
        target.write_bytes(b"version-2-longer")
        assert wait_until(lambda: len(received) == 2, 3.0)
    finally:
        monitor.stop()


@pytest.mark.skipif(not WATCHDOG_AVAILABLE, reason="watchdog 未安装")
def test_watchdog_monitor_with_polling_fallback(tmp_path, qapp):
    source = tmp_path / "EasiCameraPhoto"
    source.mkdir()
    monitor = PhotoDirectoryMonitor(source, debounce_ms=80, poll_interval_ms=150, use_watchdog=True)
    received: list[str] = []
    monitor.image_detected.connect(received.append)
    monitor.start()
    try:
        assert monitor.watchdog_active
        new_image = _write(source / "20270107_103000.jpg", b"watchdog-photo")
        assert wait_until(lambda: len(received) == 1, 4.0)
        assert Path(received[0]).resolve() == new_image.resolve()
    finally:
        monitor.stop()
        assert not monitor.watchdog_active


def test_monitor_start_missing_directory(tmp_path, qapp):
    monitor = PhotoDirectoryMonitor(tmp_path / "missing", use_watchdog=False)
    with pytest.raises(FileNotFoundError):
        monitor.start()


# ---------------------------------------------------------------------------
# U 盘监控
# ---------------------------------------------------------------------------

def test_usb_monitor_insert_and_remove(qapp):
    state = {"drives": []}
    monitor = UsbMonitor(interval_ms=500, lister=lambda: list(state["drives"]))
    inserted: list[tuple[str, str]] = []
    removed: list[str] = []
    monitor.usb_inserted.connect(lambda root, label: inserted.append((root, label)))
    monitor.usb_removed.connect(removed.append)

    # 启动时已插入的 U 盘只作为基线，不弹窗
    state["drives"] = [UsbDrive("D:\\", "旧U盘")]
    monitor.start()
    try:
        monitor.check_now()
        assert inserted == []
        state["drives"] = [UsbDrive("D:\\", "旧U盘"), UsbDrive("E:\\", "课堂U盘")]
        monitor.check_now()
        assert inserted == [("E:\\", "课堂U盘")]
        assert [d.root for d in monitor.drives()] == ["D:\\", "E:\\"]
        state["drives"] = [UsbDrive("D:\\", "旧U盘")]
        monitor.check_now()
        assert removed == ["E:\\"]
    finally:
        monitor.stop()

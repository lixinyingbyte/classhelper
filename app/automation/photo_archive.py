"""展台照片归档与 U 盘导出。

归档规则：
1. 照片时间优先取文件名中的 14 位时间（如 ``20261231103000.jpg``），失败则用修改时间；
2. 按照片所在星期匹配课程：优先落在课程时间区间内的，其次取时间上最近的一节，否则“未匹配课程”；
3. 目标路径：``<归档根>/YYYY-MM-DD/<课程名或未匹配课程>/<原文件名>``；
4. 支持 dry-run：只计算目标路径并写日志，不创建目录、不移动文件。
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, Sequence

from ..models import Course
from ..schedule import match_course_by_time

LOG = logging.getLogger("helper573.archive")
UNMATCHED_COURSE = "未匹配课程"
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tif", ".tiff"}
# 同时支持连续的 yyyyMMddHHmmss，以及 yyyyMMdd_HHmmss / yyyy-MM-dd_HH-mm-ss 这类分隔写法
_FILENAME_TIME_RE = re.compile(r"(?<!\d)(\d{4})[-_]?(\d{2})[-_]?(\d{2})[_\- T]?(\d{2})[-_:]?(\d{2})[-_:]?(\d{2})(?!\d)")
_INVALID_FOLDER_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5", "COM6",
                   "COM7", "COM8", "COM9", "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6",
                   "LPT7", "LPT8", "LPT9"}
EXPORT_FOLDER_NAME = "573Helper导出"


def is_image_file(path: str | os.PathLike[str]) -> bool:
    return Path(path).suffix.lower() in IMAGE_EXTENSIONS


def list_images(directory: str | os.PathLike[str], recursive: bool = True) -> list[Path]:
    """列出目录中的图片文件，目录不存在时返回空列表。"""
    root = Path(directory)
    if not root.is_dir():
        return []
    results: list[Path] = []

    def onerror(exc: OSError) -> None:  # pragma: no cover - 权限异常时记录日志
        LOG.warning("扫描图片目录出错：%s", exc)

    if recursive:
        for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
            dirnames.sort()
            for filename in sorted(filenames):
                candidate = Path(dirpath) / filename
                if is_image_file(candidate):
                    results.append(candidate)
    else:
        try:
            for entry in sorted(root.iterdir(), key=lambda p: p.name):
                if entry.is_file() and is_image_file(entry):
                    results.append(entry)
        except OSError as exc:
            LOG.warning("读取目录失败：%s（%s）", root, exc)
    return results


def parse_photo_time(path: str | os.PathLike[str]) -> tuple[datetime, str]:
    """返回（照片时间, 时间来源）。来源为 ``filename`` 或 ``mtime``。"""
    target = Path(path)
    for match in _FILENAME_TIME_RE.finditer(target.stem):
        try:
            parts = [int(group) for group in match.groups()]
            return datetime(*parts), "filename"
        except ValueError:
            continue
    return datetime.fromtimestamp(target.stat().st_mtime), "mtime"


def sanitize_folder_name(name: str, fallback: str = "未命名课程") -> str:
    """清理课程名中的 Windows 非法路径字符，保证可作为目录名。"""
    text = unicodedata.normalize("NFKC", str(name or ""))
    text = _INVALID_FOLDER_RE.sub("_", text)
    text = " ".join(text.split()).strip(" .")
    if not text:
        text = fallback
    if text.upper() in _RESERVED_NAMES:
        text = f"_{text}"
    # 给路径长度留出余量（Windows 传统 MAX_PATH 限制）
    return text[:60].rstrip(" .") or fallback


def archive_destination(archive_root: Path, photo_time: datetime, course: Course | None, filename: str) -> Path:
    folder = sanitize_folder_name(course.name if course is not None else UNMATCHED_COURSE)
    return Path(archive_root) / photo_time.strftime("%Y-%m-%d") / folder / filename


def unique_destination(destination: Path) -> Path:
    """目标文件重名时追加 _1、_2…，不覆盖已有归档或 U 盘里的同名文件。"""
    if not destination.exists():
        return destination
    stem, suffix = destination.stem, destination.suffix
    index = 1
    while True:
        candidate = destination.with_name(f"{stem}_{index}{suffix}")
        if not candidate.exists():
            return candidate
        index += 1
        if index > 9999:  # pragma: no cover - 极端情况保护
            raise OSError(f"无法为 {destination} 生成唯一文件名")


@dataclass
class ArchiveResult:
    status: str  # moved | planned | skipped | error
    source: Path
    dest: Path | None = None
    course_name: str = ""
    period: int | None = None
    photo_time: datetime | None = None
    time_source: str = ""
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.status in ("moved", "planned", "skipped")


class PhotoArchiver:
    """把单张照片或目录中现有照片归档到课程文件夹。"""

    def __init__(self, courses: Sequence[Course], archive_root: str | os.PathLike[str], dry_run: bool = True) -> None:
        self.courses = list(courses)
        self.archive_root = Path(archive_root)
        self.dry_run = bool(dry_run)

    def archive_file(self, source: str | os.PathLike[str]) -> ArchiveResult:
        path = Path(source)
        if not is_image_file(path):
            return ArchiveResult("skipped", path, message="不是图片文件")
        try:
            if not path.is_file():
                return ArchiveResult("skipped", path, message="文件已不存在")
            photo_time, time_source = parse_photo_time(path)
            course = match_course_by_time(photo_time, self.courses)
            course_name = course.name if course is not None else UNMATCHED_COURSE
            dest = archive_destination(self.archive_root, photo_time, course, path.name)
            if path.resolve() == dest.resolve():
                return ArchiveResult(
                    "skipped", path, dest, course_name, course.period if course else None,
                    photo_time, time_source, "源文件已位于归档目标位置",
                )
            dest = unique_destination(dest)
        except OSError as exc:
            LOG.error("归档前读取照片失败：%s（%s）", path, exc)
            return ArchiveResult("error", path, message=f"读取文件失败：{exc}")
        except Exception as exc:  # noqa: BLE001 - 单文件异常不能拖垮监控
            LOG.exception("归档照片时发生未预期错误：%s", path)
            return ArchiveResult("error", path, message=str(exc))

        course_label = f"第{course.period}节 {course.name}" if course is not None else UNMATCHED_COURSE
        if self.dry_run:
            LOG.info("[DRY-RUN] 将归档：%s -> %s（匹配：%s，时间来源：%s）", path, dest, course_label, time_source)
            return ArchiveResult(
                "planned", path, dest, course_name, course.period if course else None,
                photo_time, time_source, "dry-run：未移动文件",
            )
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), str(dest))
        except PermissionError as exc:
            LOG.error("归档移动失败（权限不足或文件被占用）：%s -> %s（%s）", path, dest, exc)
            return ArchiveResult(
                "error", path, dest, course_name, course.period if course else None,
                photo_time, time_source, f"移动失败（权限不足或文件被占用）：{exc}",
            )
        except OSError as exc:
            LOG.error("归档移动失败：%s -> %s（%s）", path, dest, exc)
            return ArchiveResult(
                "error", path, dest, course_name, course.period if course else None,
                photo_time, time_source, f"移动失败：{exc}",
            )
        LOG.info("已归档：%s -> %s（匹配：%s，时间来源：%s）", path, dest, course_label, time_source)
        return ArchiveResult(
            "moved", path, dest, course_name, course.period if course else None,
            photo_time, time_source, "已移动",
        )

    def scan_existing(self, source_dir: str | os.PathLike[str]) -> list[ArchiveResult]:
        """处理目录中当前已有的全部图片（dry-run 时只输出计划）。"""
        return [self.archive_file(path) for path in list_images(source_dir)]


# ---------------------------------------------------------------------------
# U 盘导出
# ---------------------------------------------------------------------------

@dataclass
class ExportResult:
    dest_dir: Path
    copied: list[Path] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failed


def archive_day_dir(archive_root: str | os.PathLike[str], day: date) -> Path:
    return Path(archive_root) / day.isoformat()


def available_archive_courses(archive_root: str | os.PathLike[str], day: date) -> list[str]:
    """列出某天归档根下已有的课程文件夹名。"""
    day_dir = archive_day_dir(archive_root, day)
    if not day_dir.is_dir():
        return []
    try:
        return sorted(p.name for p in day_dir.iterdir() if p.is_dir())
    except OSError as exc:
        LOG.warning("读取归档日期目录失败：%s（%s）", day_dir, exc)
        return []


def list_archive_photos(archive_root: str | os.PathLike[str], day: date, folder_name: str) -> list[Path]:
    safe_folder = sanitize_folder_name(folder_name, UNMATCHED_COURSE)
    return list_images(archive_day_dir(archive_root, day) / safe_folder, recursive=False)


def export_archive_to_usb(
    archive_root: str | os.PathLike[str],
    target_root: str | os.PathLike[str],
    day: date,
    folder_name: str,
) -> ExportResult:
    """把某天某课程文件夹下的归档照片复制到 U 盘。

    目标路径：``<U盘>/573Helper导出/YYYY-MM-DD/<课程名>/<文件名>``。
    源目录不存在或 U 盘不可写时抛出 OSError，由调用方展示具体原因。
    """
    safe_folder = sanitize_folder_name(folder_name, UNMATCHED_COURSE)
    source_dir = archive_day_dir(archive_root, day) / safe_folder
    if not source_dir.is_dir():
        raise FileNotFoundError(f"归档目录不存在：{source_dir}")
    photos = list_images(source_dir, recursive=False)
    target_base = Path(target_root)
    if not target_base.is_dir():
        raise OSError(f"U 盘路径不可用：{target_base}")
    dest_dir = target_base / EXPORT_FOLDER_NAME / day.isoformat() / safe_folder
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise OSError(f"无法在 U 盘创建导出目录：{dest_dir}（{exc}）") from exc

    result = ExportResult(dest_dir)
    for photo in photos:
        destination = unique_destination(dest_dir / photo.name)
        try:
            shutil.copy2(photo, destination)
            result.copied.append(destination)
            LOG.info("已导出展台照片到 U 盘：%s -> %s", photo, destination)
        except OSError as exc:
            LOG.error("导出照片到 U 盘失败：%s -> %s（%s）", photo, destination, exc)
            result.failed.append((photo.name, str(exc)))
    return result


__all__ = [
    "ArchiveResult",
    "EXPORT_FOLDER_NAME",
    "ExportResult",
    "IMAGE_EXTENSIONS",
    "PhotoArchiver",
    "UNMATCHED_COURSE",
    "archive_day_dir",
    "archive_destination",
    "available_archive_courses",
    "export_archive_to_usb",
    "is_image_file",
    "list_archive_photos",
    "list_images",
    "parse_photo_time",
    "sanitize_folder_name",
    "unique_destination",
]

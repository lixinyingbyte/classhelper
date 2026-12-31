"""希沃展台缓存目录的过期图片清理。

规则：
- 默认保留最近 30 天（按修改时间），只清理图片文件，跳过非图片和目录；
- 跳过最近 1 小时内仍在写入的文件（修改时间在 60 分钟内）；
- dry-run 只列出待删除清单，不删除；
- 单个文件删除失败记录日志后继续处理其他文件。
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from .photo_archive import is_image_file

LOG = logging.getLogger("helper573.cleanup")


class CleanupError(RuntimeError):
    """清理目录不可用。"""


@dataclass
class CleanupResult:
    root: Path
    days: int
    min_age_minutes: int
    dry_run: bool
    now: datetime
    cutoff: datetime
    recent_cutoff: datetime
    scanned_images: int = 0
    skipped_non_image: int = 0
    skipped_not_old: int = 0
    skipped_recent: int = 0
    candidates: list[Path] = field(default_factory=list)
    deleted: list[Path] = field(default_factory=list)
    failed: list[tuple[Path, str]] = field(default_factory=list)
    walk_errors: list[str] = field(default_factory=list)

    @property
    def removed_count(self) -> int:
        return len(self.deleted) if not self.dry_run else 0

    @property
    def planned_count(self) -> int:
        return len(self.candidates)

    def summary(self) -> str:
        mode = "试运行（未删除任何文件）" if self.dry_run else "真实清理"
        lines = [
            f"{mode}：扫描图片 {self.scanned_images} 个，命中待清理 {len(self.candidates)} 个",
        ]
        if self.dry_run:
            lines.append(f"其中将删除 {len(self.candidates)} 个，删除失败 0 个")
        else:
            lines.append(f"已删除 {len(self.deleted)} 个，删除失败 {len(self.failed)} 个")
        lines.append(
            f"跳过：非图片 {self.skipped_non_image} 个，未超过 {self.days} 天 {self.skipped_not_old} 个，"
            f"最近 {self.min_age_minutes} 分钟内修改 {self.skipped_recent} 个"
        )
        return "\n".join(lines)


def cleanup_cache(
    root: str | os.PathLike[str],
    days: int = 30,
    dry_run: bool = True,
    now: datetime | None = None,
    min_age_minutes: int = 60,
) -> CleanupResult:
    """清理 ``root`` 下修改时间早于 ``days`` 天且 1 小时内未修改的图片。"""
    directory = Path(root)
    if not directory.exists():
        raise CleanupError(f"清理目录不存在：{directory}")
    if not directory.is_dir():
        raise CleanupError(f"清理路径不是目录：{directory}")
    if days < 1:
        raise CleanupError("保留天数必须大于 0")
    if min_age_minutes < 0:
        raise CleanupError("写入保护时间不能为负数")

    current = now or datetime.now()
    cutoff = current - timedelta(days=days)
    recent_cutoff = current - timedelta(minutes=min_age_minutes)
    result = CleanupResult(
        root=directory,
        days=days,
        min_age_minutes=min_age_minutes,
        dry_run=bool(dry_run),
        now=current,
        cutoff=cutoff,
        recent_cutoff=recent_cutoff,
    )

    def on_walk_error(exc: OSError) -> None:
        message = f"遍历目录失败：{exc.filename or directory}（{exc}）"
        result.walk_errors.append(message)
        LOG.warning("%s", message)

    for dirpath, dirnames, filenames in os.walk(directory, onerror=on_walk_error):
        dirnames.sort()
        for filename in sorted(filenames):
            file_path = Path(dirpath) / filename
            if not is_image_file(file_path):
                result.skipped_non_image += 1
                continue
            result.scanned_images += 1
            try:
                stat = file_path.stat()
            except OSError as exc:
                message = f"读取文件信息失败：{exc}"
                result.failed.append((file_path, message))
                LOG.error("清理时%s：%s（%s）", "读取文件信息失败" if not dry_run else "统计文件失败", file_path, exc)
                continue
            mtime = datetime.fromtimestamp(stat.st_mtime)
            # 先做“最近 1 小时仍在写入”的保护，再做 30 天过期判断
            if mtime > recent_cutoff:
                result.skipped_recent += 1
                LOG.info("跳过最近 %d 分钟内仍在写入的文件：%s", min_age_minutes, file_path)
                continue
            if mtime > cutoff:
                result.skipped_not_old += 1
                continue
            result.candidates.append(file_path)

    if result.dry_run:
        for file_path in result.candidates:
            LOG.info("[DRY-RUN] 将清理（早于 %s）：%s", cutoff.strftime("%Y-%m-%d %H:%M"), file_path)
        LOG.info("清理试运行完成：%s", result.summary().replace("\n", "；"))
        return result

    for file_path in result.candidates:
        try:
            os.unlink(file_path)
        except OSError as exc:
            result.failed.append((file_path, str(exc)))
            LOG.error("删除过期图片失败：%s（%s），继续处理其他文件", file_path, exc)
            continue
        result.deleted.append(file_path)
        LOG.info("已清理过期图片：%s", file_path)
    LOG.info("清理完成：%s", result.summary().replace("\n", "；"))
    return result


__all__ = ["CleanupError", "CleanupResult", "cleanup_cache"]

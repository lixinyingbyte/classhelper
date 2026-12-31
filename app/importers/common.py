"""导入器公共结构：失败异常、导入结果和文本读取。"""

from __future__ import annotations

import locale
from dataclasses import dataclass, field
from pathlib import Path

from ..models import Course, Exam, PeriodTime


class ImportFailure(Exception):
    """整个文件无法导入（文件损坏、格式不识别、没有有效数据等）。

    ``details`` 保存逐行错误，界面会原样展示，保证错误具体到文件或行。
    """

    def __init__(self, message: str, details: list[str] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = list(details or [])

    def full_message(self) -> str:
        if not self.details:
            return self.message
        shown = self.details[:20]
        lines = [self.message, ""] + [f"• {item}" for item in shown]
        if len(self.details) > len(shown):
            lines.append(f"• ……其余 {len(self.details) - len(shown)} 条未显示")
        return "\n".join(lines)


@dataclass
class ScheduleImportData:
    """课表导入结果。``periods`` 是合并原作息表后的完整作息表。"""

    courses: list[Course]
    periods: dict[int, PeriodTime]
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    source_path: str = ""
    source_type: str = ""
    sheet_name: str = ""

    def period_list(self) -> list[PeriodTime]:
        return [self.periods[p] for p in sorted(self.periods)]


@dataclass
class ExamImportData:
    """考试导入结果（未做“过滤已过期”处理，由调用方结合今天日期过滤）。"""

    exams: list[Exam]
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    source_path: str = ""


def read_text_file(path: str | Path) -> str:
    """读取文本文件，依次尝试 UTF-8（含 BOM）与 GB18030，兼容 Excel 导出的中文 CSV。"""
    target = Path(path)
    try:
        data = target.read_bytes()
    except FileNotFoundError as exc:
        raise ImportFailure(f"文件不存在：{target}") from exc
    except PermissionError as exc:
        raise ImportFailure(f"无法读取文件（权限不足或被其他程序占用）：{target}") from exc
    except OSError as exc:
        raise ImportFailure(f"无法读取文件：{target}（{exc}）") from exc
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    # 最后兜底：系统默认编码；仍失败则用替换字符，避免整个文件打不开
    fallback = locale.getpreferredencoding(False)
    try:
        return data.decode(fallback, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")

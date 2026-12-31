"""配置管理：默认值、容错校验、原子读写、关机计划计算。

配置文件是唯一的事实来源。配置项集中在 ``default_config`` 中，界面、任务计划程序、
归档与清理模块都从这里读取，避免在业务代码里散落魔法数字。
"""

from __future__ import annotations

import copy
import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from . import paths
from .countdowns import DEFAULT_GAOKAO_END_DAY, DEFAULT_GAOKAO_END_MONTH
from .models import Course, Exam, PeriodTime
from .parsing import parse_period, parse_time, parse_weekday

LOG = logging.getLogger("helper573.config")

DEFAULT_PERIOD_SPECS: tuple[tuple[int, str, str], ...] = (
    (1, "08:00", "08:45"),
    (2, "08:55", "09:40"),
    (3, "10:10", "10:55"),
    (4, "11:05", "11:50"),
    (5, "14:00", "14:45"),
    (6, "14:55", "15:40"),
    (7, "15:50", "16:35"),
    (8, "16:45", "17:30"),
)


def default_periods() -> list[dict[str, Any]]:
    return [{"period": p, "start": s, "end": e} for p, s, e in DEFAULT_PERIOD_SPECS]


def default_config() -> dict[str, Any]:
    """返回一份全新的默认配置。每次调用都是独立副本。"""
    return {
        "version": 1,
        "schedule": {
            "source_path": "",
            "source_type": "",
            "last_import": "",
        },
        "periods": default_periods(),
        "courses": [],
        "exams": [],
        "exam_source_path": "",
        "exam_last_import": "",
        "gaokao": {
            "end_month": DEFAULT_GAOKAO_END_MONTH,
            "end_day": DEFAULT_GAOKAO_END_DAY,
        },
        "running": {
            "enabled": True,
            "time": "10:00",
            "sound": True,
            "shutdown": True,
            "last_reminded_date": "",
        },
        "shutdown": {
            "enabled": True,
            # 10:00 由“跑操提醒后关机”覆盖，定时关机列表默认放中午与晚上
            "times": ["12:00", "21:00"],
        },
        "archive": {
            "source_dir": "",
            "archive_dir": "",  # 留空表示使用 paths.default_archive_dir()
            "watch_enabled": True,
            "dry_run": True,
            "delay_ms": 1500,
        },
        "cleanup": {
            "enabled": False,
            "mode": "daily",  # daily | startup
            "time": "22:30",
            "days": 30,
            "dry_run": True,
            "min_age_minutes": 60,
            "last_run_date": "",
        },
        "overlay": {
            "visible": True,
            "opacity": 0.90,
            "font_size": 13,
            "margin_top": 18,
            "margin_right": 18,
        },
        "updated_at": "",
    }


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes", "on"):
            return True
        if lowered in ("false", "0", "no", "off"):
            return False
    return default


def _as_int(value: Any, default: int, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        if isinstance(value, bool):
            raise ValueError
        number = int(float(value))
    except (TypeError, ValueError):
        return default
    if minimum is not None:
        number = max(minimum, number)
    if maximum is not None:
        number = min(maximum, number)
    return number


def _as_float(value: Any, default: float, minimum: float | None = None, maximum: float | None = None) -> float:
    try:
        if isinstance(value, bool):
            raise ValueError
        number = float(value)
    except (TypeError, ValueError):
        return default
    if minimum is not None:
        number = max(minimum, number)
    if maximum is not None:
        number = min(maximum, number)
    return number


def _as_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value)


def _as_time(value: Any, default: str) -> str:
    try:
        return parse_time(value)
    except Exception:  # noqa: BLE001 - 配置容错，回退默认值
        return default


def _as_date_key(value: Any) -> str:
    text = _as_str(value).strip()
    try:
        datetime.strptime(text, "%Y-%m-%d")
        return text
    except ValueError:
        return ""


def _normalize_time_list(value: Any, default: list[str]) -> list[str]:
    if not isinstance(value, list):
        return list(default)
    result: set[str] = set()
    for item in value:
        try:
            result.add(parse_time(item))
        except Exception:  # noqa: BLE001
            LOG.warning("忽略非法时间配置项：%r", item)
    return sorted(result)


def _valid_gaokao_end(month: Any, day: Any) -> tuple[int, int] | None:
    try:
        m, d = int(month), int(day)
        datetime(2028, m, d)  # 闰年用于校验 2 月 29 日
    except (TypeError, ValueError):
        return None
    if (m, d) < (6, 7):
        return None
    return m, d


def _normalize_periods(raw: Any) -> list[PeriodTime]:
    if raw is None:
        return [PeriodTime.from_dict(item) for item in default_periods()]
    if not isinstance(raw, list):
        LOG.warning("作息时间配置不是列表，使用默认作息时间")
        return [PeriodTime.from_dict(item) for item in default_periods()]
    by_period: dict[int, PeriodTime] = {}
    for index, item in enumerate(raw, 1):
        try:
            if isinstance(item, PeriodTime):
                period = item
            elif isinstance(item, Mapping):
                period = PeriodTime.from_dict(item)
            else:
                raise ValueError("条目不是对象")
            by_period[period.period] = period
        except Exception as exc:  # noqa: BLE001
            LOG.warning("忽略无效作息时间第 %d 项：%s", index, exc)
    return [by_period[p] for p in sorted(by_period)]


def _normalize_courses(raw: Any, periods: list[PeriodTime]) -> list[Course]:
    if not isinstance(raw, list):
        return []
    period_map = {p.period: p for p in periods}
    result: list[Course] = []
    for index, item in enumerate(raw, 1):
        try:
            if isinstance(item, Course):
                course = item
            elif isinstance(item, Mapping):
                try:
                    course = Course.from_dict(item)
                except Exception:
                    # 允许手工配置只写 星期/节次/课程名，时间从作息表补齐
                    weekday = parse_weekday(item.get("weekday", item.get("星期", item.get("周几"))))
                    period_no = parse_period(item.get("period", item.get("节次", item.get("节"))))
                    period_time = period_map.get(period_no)
                    if period_time is None:
                        raise ValueError(f"第{period_no}节没有对应的作息时间") from None
                    name = item.get("name", item.get("课程", item.get("课程名", item.get("课程名称"))))
                    course = Course(weekday, period_no, name, period_time.start, period_time.end)
            else:
                raise ValueError("条目不是对象")
            result.append(course)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("忽略无效课程第 %d 项：%s", index, exc)
    result.sort(key=lambda c: (c.weekday, c.start, c.period, c.name))
    return result


def _normalize_exams(raw: Any) -> list[Exam]:
    if not isinstance(raw, list):
        return []
    by_key: dict[tuple[Any, str], Exam] = {}
    for index, item in enumerate(raw, 1):
        try:
            if isinstance(item, Exam):
                exam = item
            elif isinstance(item, Mapping):
                exam = Exam.from_dict(item)
            else:
                raise ValueError("条目不是对象")
            by_key[(exam.date, exam.name)] = exam
        except Exception as exc:  # noqa: BLE001
            LOG.warning("忽略无效考试第 %d 项：%s", index, exc)
    return sorted(by_key.values(), key=lambda e: (e.date, e.name))


def normalize_config(raw: Any) -> dict[str, Any]:
    """把任意来源的配置归一化成完整、类型正确的配置字典。"""
    cfg = default_config()
    if not isinstance(raw, Mapping):
        return cfg

    # 逐段合并，缺失字段用默认值补齐
    for section in ("schedule", "gaokao", "running", "shutdown", "archive", "cleanup", "overlay"):
        if isinstance(raw.get(section), Mapping):
            cfg[section].update({k: v for k, v in raw[section].items() if k in cfg[section]})

    # schedule / 考试来源
    cfg["schedule"]["source_path"] = _as_str(cfg["schedule"].get("source_path")).strip()
    cfg["schedule"]["source_type"] = _as_str(cfg["schedule"].get("source_type")).strip().lower()
    cfg["schedule"]["last_import"] = _as_str(cfg["schedule"].get("last_import")).strip()
    cfg["exam_source_path"] = _as_str(raw.get("exam_source_path")).strip()
    cfg["exam_last_import"] = _as_str(raw.get("exam_last_import")).strip()

    # 作息与课程
    periods = _normalize_periods(raw.get("periods")) if "periods" in raw else _normalize_periods(None)
    cfg["periods"] = [p.to_dict() for p in periods]
    cfg["courses"] = [c.to_dict() for c in _normalize_courses(raw.get("courses", []), periods)]

    # 考试与高考
    cfg["exams"] = [e.to_dict() for e in _normalize_exams(raw.get("exams", []))]
    end = _valid_gaokao_end(cfg["gaokao"].get("end_month"), cfg["gaokao"].get("end_day"))
    if end is None:
        LOG.warning(
            "高考结束日配置无效（%r 月 %r 日），已回退为 %d 月 %d 日",
            cfg["gaokao"].get("end_month"), cfg["gaokao"].get("end_day"),
            DEFAULT_GAOKAO_END_MONTH, DEFAULT_GAOKAO_END_DAY,
        )
        end = (DEFAULT_GAOKAO_END_MONTH, DEFAULT_GAOKAO_END_DAY)
    cfg["gaokao"]["end_month"], cfg["gaokao"]["end_day"] = end

    # 跑操提醒
    cfg["running"]["enabled"] = _as_bool(cfg["running"].get("enabled"), True)
    cfg["running"]["time"] = _as_time(cfg["running"].get("time"), "10:00")
    cfg["running"]["sound"] = _as_bool(cfg["running"].get("sound"), True)
    cfg["running"]["shutdown"] = _as_bool(cfg["running"].get("shutdown"), True)
    cfg["running"]["last_reminded_date"] = _as_date_key(cfg["running"].get("last_reminded_date"))

    # 定时关机
    cfg["shutdown"]["enabled"] = _as_bool(cfg["shutdown"].get("enabled"), True)
    cfg["shutdown"]["times"] = _normalize_time_list(cfg["shutdown"].get("times"), ["12:00", "21:00"])

    # 展台归档
    cfg["archive"]["source_dir"] = _as_str(cfg["archive"].get("source_dir")).strip()
    cfg["archive"]["archive_dir"] = _as_str(cfg["archive"].get("archive_dir")).strip()
    cfg["archive"]["watch_enabled"] = _as_bool(cfg["archive"].get("watch_enabled"), True)
    cfg["archive"]["dry_run"] = _as_bool(cfg["archive"].get("dry_run"), True)
    cfg["archive"]["delay_ms"] = _as_int(cfg["archive"].get("delay_ms"), 1500, 1000, 2000)

    # 缓存清理
    cfg["cleanup"]["enabled"] = _as_bool(cfg["cleanup"].get("enabled"), False)
    mode = _as_str(cfg["cleanup"].get("mode"), "daily").lower()
    cfg["cleanup"]["mode"] = mode if mode in ("daily", "startup") else "daily"
    cfg["cleanup"]["time"] = _as_time(cfg["cleanup"].get("time"), "22:30")
    cfg["cleanup"]["days"] = _as_int(cfg["cleanup"].get("days"), 30, 1, 3650)
    cfg["cleanup"]["dry_run"] = _as_bool(cfg["cleanup"].get("dry_run"), True)
    cfg["cleanup"]["min_age_minutes"] = _as_int(cfg["cleanup"].get("min_age_minutes"), 60, 1, 24 * 60)
    cfg["cleanup"]["last_run_date"] = _as_date_key(cfg["cleanup"].get("last_run_date"))

    # 悬浮窗
    cfg["overlay"]["visible"] = _as_bool(cfg["overlay"].get("visible"), True)
    cfg["overlay"]["opacity"] = round(_as_float(cfg["overlay"].get("opacity"), 0.90, 0.35, 1.0), 2)
    cfg["overlay"]["font_size"] = _as_int(cfg["overlay"].get("font_size"), 13, 10, 24)
    cfg["overlay"]["margin_top"] = _as_int(cfg["overlay"].get("margin_top"), 18, 0, 400)
    cfg["overlay"]["margin_right"] = _as_int(cfg["overlay"].get("margin_right"), 18, 0, 400)
    cfg["updated_at"] = _as_str(raw.get("updated_at"))
    return cfg


def load_config(path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """读取配置；文件不存在或损坏时回退默认配置并记录日志。"""
    target = Path(path) if path else paths.config_path()
    if not target.exists():
        return default_config()
    try:
        with target.open("r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        LOG.error("读取配置文件失败：%s（%s），将使用默认配置", target, exc)
        try:
            backup = target.with_name(f"config.corrupt-{datetime.now():%Y%m%d-%H%M%S}.json")
            os.replace(target, backup)
            LOG.error("损坏的配置文件已备份为：%s", backup)
        except OSError as backup_exc:
            LOG.warning("备份损坏配置失败：%s", backup_exc)
        return default_config()
    if not isinstance(data, Mapping):
        LOG.error("配置文件根节点不是对象：%s，将使用默认配置", target)
        return default_config()
    return normalize_config(data)


def save_config(config: Mapping[str, Any], path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """校验后原子写入配置文件，返回实际保存的归一化配置。"""
    target = Path(path) if path else paths.config_path()
    normalized = normalize_config(config)
    normalized["updated_at"] = datetime.now().isoformat(timespec="seconds")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(normalized, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except OSError as exc:
        LOG.error("保存配置文件失败：%s（%s）", target, exc)
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise OSError(f"保存配置失败：{target}（{exc}）") from exc
    return normalized


def effective_shutdown_plan(config: Mapping[str, Any]) -> dict[str, str]:
    """计算生效的每日关机时间表：``{"HH:MM": "原因"}``，按时间升序。

    跑操提醒勾选了“提醒后自动关机”时，跑操时间也会注册关机任务；
    若与定时关机时间重合，原因以“跑操提醒后关机”为准。
    """
    plan: dict[str, str] = {}
    shutdown = config.get("shutdown", {})
    if _as_bool(shutdown.get("enabled"), True):
        for value in shutdown.get("times", []):
            try:
                plan[parse_time(value)] = "每日定时关机"
            except Exception:  # noqa: BLE001
                continue
    running = config.get("running", {})
    if _as_bool(running.get("enabled"), True) and _as_bool(running.get("shutdown"), True):
        plan[_as_time(running.get("time"), "10:00")] = "跑操提醒后关机"
    return {key: plan[key] for key in sorted(plan)}


def clone_config(config: Mapping[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(dict(config))


def resolve_archive_root(config: Mapping[str, Any]) -> Path:
    """归档根目录：配置为空时使用“图片/展台归档”。"""
    configured = _as_str(config.get("archive", {}).get("archive_dir")).strip()
    return Path(configured).expanduser() if configured else paths.default_archive_dir()

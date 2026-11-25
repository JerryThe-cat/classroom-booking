"""统一使用 Asia/Shanghai 时区生成带偏移量的 ISO 8601 时间。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone, tzinfo

try:  # Windows 上未安装 tzdata 时退化为固定 +08:00（中国无夏令时）。
    from zoneinfo import ZoneInfo

    APP_TZ: tzinfo = ZoneInfo("Asia/Shanghai")
    APP_TZ_NAME = "Asia/Shanghai"
except Exception:  # pragma: no cover - 仅在缺少时区数据库时触发
    APP_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")
    APP_TZ_NAME = "UTC+08:00"


def now() -> datetime:
    return datetime.now(APP_TZ)


def to_iso(value: datetime | None = None) -> str:
    """输出与接口契约一致的时间，例如 2026-11-15T10:00:00+08:00。"""
    value = value or now()
    if value.tzinfo is None:
        value = value.replace(tzinfo=APP_TZ)
    return value.astimezone(APP_TZ).isoformat(timespec="seconds")


def parse_iso(text: str) -> datetime:
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=APP_TZ)
    return value.astimezone(APP_TZ)

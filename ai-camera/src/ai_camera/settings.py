"""配置加载：默认值 < config.json < .env < 环境变量 < 命令行参数。"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping


class SettingsError(ValueError):
    """配置不合法时抛出，错误消息中绝不能包含设备 Token。"""


DEFAULTS: dict[str, Any] = {
    "backend_url": "http://43.143.4.4",
    "device_id": "",
    "device_token": "",
    "source": "0",
    "detector": "onnx",
    "model_path": "models/yolov8n.onnx",
    "person_classes": "0",
    "source_mode": "REAL",
    "inference_interval_seconds": 2.0,
    "report_interval_seconds": 0.0,
    "confidence_threshold": 0.35,
    "nms_iou_threshold": 0.45,
    "track_iou_threshold": 0.3,
    "track_center_distance_ratio": 0.25,
    "track_timeout_seconds": 8.0,
    "min_hits_to_confirm": 2,
    "camera_reconnect_seconds": 5.0,
    "request_timeout_seconds": 10.0,
    "config_refresh_seconds": 3600.0,
    "report_retry_max": 5,
    "report_backoff_seconds": 1.0,
    "report_queue_limit": 60,
    "state_file": "state/camera-state.json",
    "csv_log": "logs/occupancy.csv",
    "csv_max_bytes": 5_000_000,
    "csv_backups": 3,
    "preview": False,
    "dry_run": False,
    "log_level": "INFO",
}

ENV_MAP: dict[str, str] = {
    "AI_CAMERA_BACKEND_URL": "backend_url",
    "AI_CAMERA_DEVICE_ID": "device_id",
    "AI_CAMERA_DEVICE_TOKEN": "device_token",
    "AI_CAMERA_SOURCE": "source",
    "AI_CAMERA_DETECTOR": "detector",
    "AI_CAMERA_MODEL_PATH": "model_path",
    "AI_CAMERA_PERSON_CLASSES": "person_classes",
    "AI_CAMERA_SOURCE_MODE": "source_mode",
    "AI_CAMERA_INFERENCE_INTERVAL_SECONDS": "inference_interval_seconds",
    "AI_CAMERA_REPORT_INTERVAL_SECONDS": "report_interval_seconds",
    "AI_CAMERA_CONFIDENCE_THRESHOLD": "confidence_threshold",
    "AI_CAMERA_NMS_IOU_THRESHOLD": "nms_iou_threshold",
    "AI_CAMERA_TRACK_IOU_THRESHOLD": "track_iou_threshold",
    "AI_CAMERA_TRACK_CENTER_DISTANCE_RATIO": "track_center_distance_ratio",
    "AI_CAMERA_TRACK_TIMEOUT_SECONDS": "track_timeout_seconds",
    "AI_CAMERA_MIN_HITS_TO_CONFIRM": "min_hits_to_confirm",
    "AI_CAMERA_CAMERA_RECONNECT_SECONDS": "camera_reconnect_seconds",
    "AI_CAMERA_REQUEST_TIMEOUT_SECONDS": "request_timeout_seconds",
    "AI_CAMERA_CONFIG_REFRESH_SECONDS": "config_refresh_seconds",
    "AI_CAMERA_REPORT_RETRY_MAX": "report_retry_max",
    "AI_CAMERA_REPORT_BACKOFF_SECONDS": "report_backoff_seconds",
    "AI_CAMERA_REPORT_QUEUE_LIMIT": "report_queue_limit",
    "AI_CAMERA_STATE_FILE": "state_file",
    "AI_CAMERA_CSV_LOG": "csv_log",
    "AI_CAMERA_CSV_MAX_BYTES": "csv_max_bytes",
    "AI_CAMERA_CSV_BACKUPS": "csv_backups",
    "AI_CAMERA_PREVIEW": "preview",
    "AI_CAMERA_DRY_RUN": "dry_run",
    "AI_CAMERA_LOG_LEVEL": "log_level",
}

BOOL_FIELDS = {"preview", "dry_run"}
INT_FIELDS = {
    "min_hits_to_confirm",
    "report_retry_max",
    "report_queue_limit",
    "csv_max_bytes",
    "csv_backups",
}
FLOAT_FIELDS = {
    "inference_interval_seconds",
    "report_interval_seconds",
    "confidence_threshold",
    "nms_iou_threshold",
    "track_iou_threshold",
    "track_center_distance_ratio",
    "track_timeout_seconds",
    "camera_reconnect_seconds",
    "request_timeout_seconds",
    "config_refresh_seconds",
    "report_backoff_seconds",
}
PATH_FIELDS = {"state_file", "csv_log", "model_path"}


@dataclass(frozen=True)
class Settings:
    backend_url: str
    device_id: str
    device_token: str = field(repr=False)
    source: str = "0"
    detector: str = "onnx"
    model_path: Path | None = None
    person_classes: tuple[int, ...] = (0,)
    source_mode: str = "REAL"
    inference_interval_seconds: float = 2.0
    report_interval_seconds: float = 0.0
    confidence_threshold: float = 0.35
    nms_iou_threshold: float = 0.45
    track_iou_threshold: float = 0.3
    track_center_distance_ratio: float = 0.25
    track_timeout_seconds: float = 8.0
    min_hits_to_confirm: int = 2
    camera_reconnect_seconds: float = 5.0
    request_timeout_seconds: float = 10.0
    config_refresh_seconds: float = 3600.0
    report_retry_max: int = 5
    report_backoff_seconds: float = 1.0
    report_queue_limit: int = 60
    state_file: Path = Path("state/camera-state.json")
    csv_log: Path = Path("logs/occupancy.csv")
    csv_max_bytes: int = 5_000_000
    csv_backups: int = 3
    preview: bool = False
    dry_run: bool = False
    log_level: str = "INFO"

    @property
    def source_is_number(self) -> bool:
        return self.source.isdigit()

    def camera_source_arg(self) -> int | str:
        return int(self.source) if self.source_is_number else self.source

    def public_summary(self) -> dict[str, Any]:
        """用于日志/自检输出，永不包含 device_token。"""
        return {
            "backend_url": self.backend_url,
            "device_id": self.device_id,
            "source": sanitize_source_label(self.source),
            "detector": self.detector,
            "model_path": str(self.model_path) if self.model_path else None,
            "source_mode": self.source_mode,
            "inference_interval_seconds": self.inference_interval_seconds,
            "report_interval_seconds": self.report_interval_seconds,
            "track_timeout_seconds": self.track_timeout_seconds,
            "min_hits_to_confirm": self.min_hits_to_confirm,
            "dry_run": self.dry_run,
        }


def sanitize_source_label(source: str) -> str:
    """隐藏 RTSP 地址中的用户名和密码，避免日志泄露凭据。"""
    if "://" not in source:
        return source
    scheme, rest = source.split("://", 1)
    if "@" in rest:
        rest = "***@" + rest.rsplit("@", 1)[1]
    return f"{scheme}://{rest}"


def parse_bool(value: Any, key: str) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "no", "n", "off"}:
        return False
    raise SettingsError(f"{key} 需要布尔值（true/false），实际为 {value!r}")


def parse_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values


def _coerce(key: str, value: Any) -> Any:
    if key in BOOL_FIELDS:
        return parse_bool(value, key)
    if key in INT_FIELDS:
        try:
            return int(value)
        except (TypeError, ValueError) as exc:
            raise SettingsError(f"{key} 需要整数，实际为 {value!r}") from exc
    if key in FLOAT_FIELDS:
        try:
            return float(value)
        except (TypeError, ValueError) as exc:
            raise SettingsError(f"{key} 需要数字，实际为 {value!r}") from exc
    if key == "person_classes":
        if isinstance(value, (list, tuple)):
            items = value
        else:
            items = str(value).replace("，", ",").split(",")
        try:
            return tuple(int(item) for item in items if str(item).strip() != "")
        except (TypeError, ValueError) as exc:
            raise SettingsError("person_classes 需要逗号分隔的类别编号") from exc
    if key in {"backend_url", "device_id", "device_token", "source", "detector", "source_mode", "log_level"}:
        return str(value).strip()
    return value


def load_settings(
    config_path: str | Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
    overrides: Mapping[str, Any] | None = None,
    require_credentials: bool = True,
    cwd: str | Path | None = None,
) -> Settings:
    cwd_path = Path(cwd or os.getcwd())
    config_file: Path | None = None
    if config_path:
        config_file = Path(config_path)
        if not config_file.is_absolute():
            config_file = cwd_path / config_file
        if not config_file.exists():
            raise SettingsError(f"配置文件不存在：{config_file}")
    else:
        candidate = cwd_path / "config.json"
        if candidate.exists():
            config_file = candidate

    raw: dict[str, Any] = dict(DEFAULTS)

    if config_file is not None:
        try:
            data = json.loads(config_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise SettingsError(f"配置文件不是合法 JSON：{config_file} ({exc})") from exc
        if not isinstance(data, dict):
            raise SettingsError("配置文件根节点必须是对象")
        for key, value in data.items():
            if key.startswith("_") or key not in DEFAULTS:
                continue
            raw[key] = value

    dotenv_base = config_file.parent if config_file is not None else cwd_path
    dotenv_file = dotenv_base / ".env"
    dotenv_values = parse_dotenv(dotenv_file) if dotenv_file.exists() else {}
    env_values = dict(dotenv_values)
    env_values.update(dict(os.environ if env is None else env))
    for env_key, field_name in ENV_MAP.items():
        if env_key in env_values and str(env_values[env_key]).strip() != "":
            raw[field_name] = env_values[env_key]

    for key, value in (overrides or {}).items():
        if value is None:
            continue
        if key not in DEFAULTS:
            raise SettingsError(f"未知配置项：{key}")
        raw[key] = value

    typed = {key: _coerce(key, value) for key, value in raw.items()}

    base_dir = config_file.parent if config_file is not None else cwd_path
    for key in PATH_FIELDS:
        value = typed.get(key)
        if value in (None, ""):
            typed[key] = None
            continue
        path = Path(str(value)).expanduser()
        if not path.is_absolute():
            path = base_dir / path
        typed[key] = path

    settings = Settings(**typed)
    validate(settings, require_credentials=require_credentials)
    return settings


def validate(settings: Settings, *, require_credentials: bool = True) -> None:
    if require_credentials:
        if not settings.device_id:
            raise SettingsError("缺少 device_id，请设置 AI_CAMERA_DEVICE_ID 或 --device-id")
        if not settings.device_token:
            raise SettingsError("缺少 device_token，请设置 AI_CAMERA_DEVICE_TOKEN 或 --device-token")
    if not settings.backend_url.startswith(("http://", "https://")):
        raise SettingsError("backend_url 必须以 http:// 或 https:// 开头")
    if settings.source_mode not in {"REAL", "SIMULATED"}:
        raise SettingsError("source_mode 只能为 REAL 或 SIMULATED")
    if settings.detector not in {"onnx", "opencv", "ultralytics", "mock"}:
        raise SettingsError("detector 只能为 onnx、opencv、ultralytics 或 mock")
    if settings.detector in {"onnx", "opencv", "ultralytics"} and settings.model_path is None:
        raise SettingsError("使用真实模型时必须配置 model_path")
    if settings.inference_interval_seconds < 0.5:
        raise SettingsError("inference_interval_seconds 不能小于 0.5 秒")
    if settings.report_interval_seconds < 0:
        raise SettingsError("report_interval_seconds 不能为负数")
    if not 0 < settings.confidence_threshold <= 1:
        raise SettingsError("confidence_threshold 必须在 (0, 1] 区间")
    if not 0 < settings.nms_iou_threshold <= 1:
        raise SettingsError("nms_iou_threshold 必须在 (0, 1] 区间")
    if not 0 <= settings.track_iou_threshold <= 1:
        raise SettingsError("track_iou_threshold 必须在 [0, 1] 区间")
    if settings.track_center_distance_ratio < 0:
        raise SettingsError("track_center_distance_ratio 不能为负数")
    if settings.track_timeout_seconds <= 0:
        raise SettingsError("track_timeout_seconds 必须大于 0")
    if settings.min_hits_to_confirm < 1:
        raise SettingsError("min_hits_to_confirm 至少为 1")
    if settings.report_retry_max < 0:
        raise SettingsError("report_retry_max 不能为负数")
    if settings.report_queue_limit < 1:
        raise SettingsError("report_queue_limit 至少为 1")
    if settings.request_timeout_seconds <= 0:
        raise SettingsError("request_timeout_seconds 必须大于 0")

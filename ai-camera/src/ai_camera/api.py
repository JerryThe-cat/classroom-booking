"""后端设备接口客户端。

只用 Python 标准库，避免在教室边缘设备上安装额外网络依赖。
所有请求都携带 X-Device-Id / X-Device-Token，但异常和日志中不包含 Token。
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from . import __version__


class ApiError(Exception):
    def __init__(self, status: int, message: str, error_code: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.error_code = error_code

    def __str__(self) -> str:
        suffix = f" [{self.error_code}]" if self.error_code else ""
        return f"HTTP {self.status}{suffix}: {self.message}"


class DeviceAuthError(ApiError):
    """设备 ID/Token 无效，继续重试没有意义。"""


class ValidationError(ApiError):
    """请求字段不符合契约，例如占用率不一致。"""


class TransportError(Exception):
    """网络不可达、超时或响应不是合法 JSON，可重试。"""


@dataclass(frozen=True)
class CameraConfig:
    classroom_id: int
    room_no: str
    seat_count: int
    report_interval_seconds: float
    stale_after_seconds: int
    server_time: str

    def public_summary(self) -> dict[str, Any]:
        return {
            "classroomId": self.classroom_id,
            "roomNo": self.room_no,
            "seatCount": self.seat_count,
            "reportIntervalSeconds": self.report_interval_seconds,
            "staleAfterSeconds": self.stale_after_seconds,
            "serverTime": self.server_time,
        }


class BackendClient:
    def __init__(
        self,
        base_url: str,
        device_id: str,
        device_token: str,
        *,
        timeout_seconds: float = 10.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.device_id = device_id
        self._device_token = device_token
        self.timeout_seconds = timeout_seconds

    def _headers(self) -> dict[str, str]:
        return {
            "X-Device-Id": self.device_id,
            "X-Device-Token": self._device_token,
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
            "User-Agent": f"ai-camera-client/{__version__}",
        }

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        request = urllib.request.Request(url, data=data, method=method, headers=self._headers())
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                raw = response.read()
                status = response.status
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            status = exc.code
            payload = _loads(raw)
            message = str(payload.get("message") or payload.get("error") or "请求失败")
            error_code = str(payload.get("errorCode") or payload.get("code") or "")
            if status == 401:
                raise DeviceAuthError(status, message, error_code) from None
            if status in {400, 404, 409, 422}:
                raise ValidationError(status, message, error_code) from None
            raise ApiError(status, message, error_code) from None
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise TransportError(f"无法连接后端：{reason}") from None

        payload = _loads(raw)
        if status >= 400:
            raise ApiError(status, str(payload.get("message") or "请求失败"))
        code = payload.get("code")
        if code is not None and int(code) != 200:
            raise ApiError(int(code), str(payload.get("message") or "后端返回业务错误"))
        data = payload.get("data")
        if not isinstance(data, dict):
            raise TransportError("后端响应缺少 data 对象")
        return data

    def get_config(self) -> CameraConfig:
        data = self._request("GET", "/api/v1/ai/config")
        try:
            seat_count = int(data["seatCount"])
            classroom_id = int(data["classroomId"])
            report_interval = float(data["reportIntervalSeconds"])
        except (KeyError, TypeError, ValueError) as exc:
            raise TransportError("配置响应字段不完整") from exc
        if seat_count <= 0:
            raise ValidationError(422, "后端返回的 seatCount 必须大于 0", "INVALID_SEAT_COUNT")
        if report_interval <= 0:
            raise TransportError("后端返回的 reportIntervalSeconds 必须大于 0")
        return CameraConfig(
            classroom_id=classroom_id,
            room_no=str(data.get("roomNo") or ""),
            seat_count=seat_count,
            report_interval_seconds=report_interval,
            stale_after_seconds=int(data.get("staleAfterSeconds") or 0),
            server_time=str(data.get("serverTime") or ""),
        )

    def report(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/api/v1/ai/occupancy/report", payload)


def _loads(raw: bytes) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TransportError("后端返回内容不是合法 JSON") from exc
    if not isinstance(payload, dict):
        raise TransportError("后端返回内容不是 JSON 对象")
    return payload

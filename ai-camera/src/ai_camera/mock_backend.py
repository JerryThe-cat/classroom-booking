"""仅供开发/自动化测试使用的本地 Mock 后端。

严格模拟现有 Spring Boot 的 AI 接口行为：
- 设备头鉴权；
- 按 seatCount 重算占用率并校验 0.05 误差；
- (deviceId, sequence) 幂等；
- 乱序上报不覆盖当前值。

不得把该 Mock 服务用于正式验收或生产环境。
"""

from __future__ import annotations

import hmac
import json
import threading
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class MockAiBackend:
    def __init__(
        self,
        *,
        device_id: str = "cam-test-01",
        device_token: str = "test-token",
        classroom_id: int = 4,
        room_no: str = "A101",
        seat_count: int = 96,
        report_interval_seconds: int = 30,
        stale_after_seconds: int = 300,
        host: str = "127.0.0.1",
        port: int = 0,
    ) -> None:
        self.device_id = device_id
        self.device_token = device_token
        self.classroom_id = classroom_id
        self.room_no = room_no
        self.seat_count = seat_count
        self.report_interval_seconds = report_interval_seconds
        self.stale_after_seconds = stale_after_seconds
        self.host = host
        self.port = port
        self.records: list[dict[str, Any]] = []
        self.current: dict[str, Any] | None = None
        self.requests: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        if self._server is None:
            raise RuntimeError("Mock 后端尚未启动")
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def start(self) -> "MockAiBackend":
        backend = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send(self, status: int, payload: dict[str, Any]) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _authorized(self) -> bool:
                device_id = self.headers.get("X-Device-Id", "")
                token = self.headers.get("X-Device-Token", "")
                ok = hmac.compare_digest(device_id, backend.device_id) and hmac.compare_digest(
                    token, backend.device_token
                )
                if not ok:
                    self._send(
                        401,
                        {
                            "code": 401,
                            "errorCode": "DEVICE_UNAUTHORIZED",
                            "message": "设备凭据无效",
                        },
                    )
                return ok

            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/api/v1/ai/config":
                    if not self._authorized():
                        return
                    with backend._lock:
                        backend.requests.append({"method": "GET", "path": self.path})
                    self._send(
                        200,
                        {
                            "code": 200,
                            "message": "success",
                            "data": {
                                "classroomId": backend.classroom_id,
                                "roomNo": backend.room_no,
                                "seatCount": backend.seat_count,
                                "reportIntervalSeconds": backend.report_interval_seconds,
                                "staleAfterSeconds": backend.stale_after_seconds,
                                "serverTime": datetime.now().astimezone().isoformat(timespec="seconds"),
                            },
                        },
                    )
                    return
                if self.path == "/__debug/records":
                    with backend._lock:
                        self._send(
                            200,
                            {
                                "records": list(backend.records),
                                "current": backend.current,
                                "requests": list(backend.requests),
                            },
                        )
                    return
                self._send(404, {"code": 404, "message": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                if self.path != "/api/v1/ai/occupancy/report":
                    self._send(404, {"code": 404, "message": "not found"})
                    return
                if not self._authorized():
                    return
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                try:
                    body = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self._send(422, {"code": 422, "errorCode": "VALIDATION_ERROR", "message": "JSON 无效"})
                    return
                with backend._lock:
                    backend.requests.append({"method": "POST", "path": self.path, "body": body})
                    status, payload = backend.handle_report(body)
                self._send(status, payload)

        self._server = ThreadingHTTPServer((self.host, self.port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def handle_report(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        required = {"classroomId", "deviceId", "headCount", "occupancyRate", "collectedAt", "source", "sequence"}
        missing = required - set(body)
        if missing:
            return 422, {
                "code": 422,
                "errorCode": "VALIDATION_ERROR",
                "message": f"缺少字段：{sorted(missing)}",
            }
        if body["deviceId"] != self.device_id or int(body["classroomId"]) != self.classroom_id:
            return 422, {
                "code": 422,
                "errorCode": "OCCUPANCY_OUT_OF_ORDER",
                "message": "设备与教室绑定关系不一致",
            }
        try:
            head_count = int(body["headCount"])
            sequence = int(body["sequence"])
            client_rate = Decimal(str(body["occupancyRate"])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            collected_at = datetime.fromisoformat(str(body["collectedAt"]))
        except (TypeError, ValueError):
            return 422, {"code": 422, "errorCode": "VALIDATION_ERROR", "message": "字段类型无效"}
        if head_count < 0 or sequence <= 0 or collected_at.tzinfo is None:
            return 422, {"code": 422, "errorCode": "VALIDATION_ERROR", "message": "字段取值无效"}
        if body["source"] not in {"REAL", "SIMULATED"}:
            return 422, {"code": 422, "errorCode": "VALIDATION_ERROR", "message": "source 无效"}

        computed = (Decimal(head_count) * 100 / Decimal(self.seat_count)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        if abs(computed - client_rate) > Decimal("0.05"):
            return 422, {
                "code": 422,
                "errorCode": "OCCUPANCY_RATE_MISMATCH",
                "message": "客户端占用率与后端计算不一致",
            }

        for record in self.records:
            if record["deviceId"] == self.device_id and record["sequence"] == sequence:
                return 200, {
                    "code": 200,
                    "message": "success",
                    "data": {"recordId": record["recordId"], "currentUpdated": False, "serverTime": ""},
                }

        record = {
            "recordId": len(self.records) + 1,
            "classroomId": self.classroom_id,
            "deviceId": self.device_id,
            "headCount": head_count,
            "seatCount": self.seat_count,
            "occupancyRate": float(computed),
            "collectedAt": collected_at.isoformat(timespec="seconds"),
            "source": body["source"],
            "sequence": sequence,
        }
        self.records.append(record)
        current_updated = True
        if self.current is not None:
            previous = datetime.fromisoformat(self.current["collectedAt"])
            current_updated = collected_at >= previous
        if current_updated:
            self.current = record
        return 200, {
            "code": 200,
            "message": "success",
            "data": {
                "recordId": record["recordId"],
                "currentUpdated": current_updated,
                "serverTime": datetime.now().astimezone().isoformat(timespec="seconds"),
            },
        }

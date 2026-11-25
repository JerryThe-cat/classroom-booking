"""占用率上报调度器。

- 后台线程发送，避免网络抖动阻塞摄像头推理；
- 失败使用有限次数指数退避，重试时复用同一个 sequence / collectedAt；
- 待发送队列有上限，超限时丢弃最旧结果，保证内存有界；
- 设备鉴权失败时停止继续上报，不伪造数据。
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Any

from .api import DeviceAuthError, ValidationError

logger = logging.getLogger("ai_camera.reporter")


class ReportDispatcher:
    def __init__(
        self,
        client: Any,
        *,
        retry_max: int = 5,
        backoff_seconds: float = 1.0,
        queue_limit: int = 60,
    ) -> None:
        if retry_max < 1:
            raise ValueError("retry_max 至少为 1")
        if queue_limit < 1:
            raise ValueError("queue_limit 至少为 1")
        self.client = client
        self.retry_max = retry_max
        self.backoff_seconds = max(0.0, backoff_seconds)
        self.queue_limit = queue_limit
        self._pending: deque[dict[str, Any]] = deque()
        self._condition = threading.Condition()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._running = False
        self._accepting = False
        self._fatal_error: Exception | None = None
        self._in_flight = 0

        self.sent_count = 0
        self.attempt_count = 0
        self.dropped_count = 0
        self.last_error: str = ""

    @property
    def fatal_error(self) -> Exception | None:
        return self._fatal_error

    @property
    def pending_count(self) -> int:
        with self._condition:
            return len(self._pending)

    def start(self) -> None:
        with self._condition:
            if self._running:
                return
            self._running = True
            self._accepting = True
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._worker, name="occupancy-reporter", daemon=True)
            self._thread.start()

    def submit(self, payload: dict[str, Any]) -> bool:
        with self._condition:
            if not self._running or not self._accepting:
                raise RuntimeError("上报器尚未启动或已停止")
            if self._fatal_error is not None:
                return False
            while len(self._pending) >= self.queue_limit:
                dropped = self._pending.popleft()
                self.dropped_count += 1
                logger.warning(
                    "上报队列已满，丢弃最旧结果 sequence=%s（上限 %s）",
                    dropped.get("sequence"),
                    self.queue_limit,
                )
            self._pending.append(payload)
            self._condition.notify()
            return True

    def flush(self, timeout: float = 30.0) -> bool:
        """等待当前队列清空，不停止工作线程。"""
        deadline = time.monotonic() + timeout
        with self._condition:
            while self._pending or self._in_flight:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)
            return True

    def stop(self, flush_timeout: float = 15.0) -> None:
        with self._condition:
            self._accepting = False
        if flush_timeout > 0:
            self.flush(flush_timeout)
        self._stop_event.set()
        with self._condition:
            self._condition.notify_all()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=5.0)
        with self._condition:
            self._running = False

    def _worker(self) -> None:
        while True:
            with self._condition:
                while not self._pending and not self._stop_event.is_set():
                    self._condition.wait()
                if not self._pending and self._stop_event.is_set():
                    break
                payload = self._pending.popleft()
                self._in_flight += 1
            try:
                self._deliver(payload)
            finally:
                with self._condition:
                    self._in_flight -= 1
                    self._condition.notify_all()
        with self._condition:
            self._running = False
            self._condition.notify_all()

    def _deliver(self, payload: dict[str, Any]) -> bool:
        sequence = payload.get("sequence")
        for attempt in range(1, self.retry_max + 1):
            self.attempt_count += 1
            try:
                result = self.client.report(payload)
            except DeviceAuthError as exc:
                self._fatal_error = exc
                self.last_error = str(exc)
                with self._condition:
                    dropped = len(self._pending)
                    self._pending.clear()
                    self.dropped_count += dropped
                    self._accepting = False
                    self._stop_event.set()
                    self._condition.notify_all()
                logger.error("设备鉴权失败，停止上报：%s", exc)
                return False
            except ValidationError as exc:
                self.last_error = str(exc)
                self.dropped_count += 1
                logger.error("上报被后端拒绝 sequence=%s：%s", sequence, exc)
                return False
            except Exception as exc:  # 网络、5xx 或未预期异常均有限重试，避免线程退出
                self.last_error = str(exc)
                if attempt >= self.retry_max:
                    self.dropped_count += 1
                    logger.error(
                        "上报失败且重试耗尽 sequence=%s（%s 次）：%s",
                        sequence,
                        attempt,
                        exc,
                    )
                    return False
                delay = self.backoff_seconds * (2 ** (attempt - 1))
                logger.warning(
                    "上报暂时失败 sequence=%s，第 %s/%s 次，%.1f 秒后重试：%s",
                    sequence,
                    attempt,
                    self.retry_max,
                    delay,
                    exc,
                )
                if self._stop_event.wait(delay):
                    self.dropped_count += 1
                    logger.warning("停止信号中断重试，sequence=%s 未发送", sequence)
                    return False
            else:
                self.sent_count += 1
                self.last_error = ""
                logger.info(
                    "上报成功 sequence=%s headCount=%s recordId=%s currentUpdated=%s",
                    sequence,
                    payload.get("headCount"),
                    result.get("recordId"),
                    result.get("currentUpdated"),
                )
                return True
        return False

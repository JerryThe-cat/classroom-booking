"""摄像头主循环。

流程：读取配置 -> 打开视频源 -> 定时抽帧 -> YOLO 检测 -> 跟踪 ->
计算人数/占用率 -> 按上报间隔发送数字。
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any, Callable
from .api import ApiError, BackendClient, CameraConfig, DeviceAuthError, TransportError, ValidationError
from .csv_log import OccupancyCsvLogger
from .detector import Detector, build_detector
from .logging_utils import configure_logging
from .occupancy import OccupancySample, build_report_payload
from .pipeline import OccupancyPipeline, draw_overlay
from .reporter import ReportDispatcher
from .sequence_store import SequenceStore
from .settings import Settings, sanitize_source_label
from .timeutil import now as wall_now
from .tracking import IouCenterTracker
from .video import FrameSource, open_source


class FatalCameraError(RuntimeError):
    pass


class DryRunClient:
    """只获取配置，不真正上报。"""

    def __init__(self, client: BackendClient, logger: logging.Logger) -> None:
        self._client = client
        self._logger = logger

    def get_config(self) -> CameraConfig:
        return self._client.get_config()

    def report(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._logger.info(
            "[DRY-RUN] 将上报 sequence=%s classroomId=%s headCount=%s occupancyRate=%s collectedAt=%s source=%s",
            payload.get("sequence"),
            payload.get("classroomId"),
            payload.get("headCount"),
            payload.get("occupancyRate"),
            payload.get("collectedAt"),
            payload.get("source"),
        )
        return {"recordId": 0, "currentUpdated": False, "serverTime": ""}


class CameraRunner:
    def __init__(
        self,
        settings: Settings,
        *,
        client: Any | None = None,
        detector: Detector | None = None,
        source: FrameSource | None = None,
        logger: logging.Logger | None = None,
        clock: Callable[[], float] | None = None,
        wall_clock: Callable[[], datetime] | None = None,
        sleeper: Callable[[float], None] | None = None,
        max_frames: int | None = None,
    ) -> None:
        self.settings = settings
        self.log = logger or configure_logging(
            settings.log_level, settings.state_file.parent / "logs", settings.device_token
        )
        self.clock = clock or time.monotonic
        self.wall_clock = wall_clock or wall_now
        self.sleep = sleeper or time.sleep
        self.max_frames = max_frames
        self._client = client or BackendClient(
            settings.backend_url,
            settings.device_id,
            settings.device_token,
            timeout_seconds=settings.request_timeout_seconds,
        )
        if settings.dry_run:
            self._client = DryRunClient(self._client, self.log)
        self._detector = detector
        self._source = source
        self._dispatcher: ReportDispatcher | None = None
        self._csv: OccupancyCsvLogger | None = None
        self._config: CameraConfig | None = None
        self._report_interval = 30.0
        self._preview_enabled = settings.preview
        self._closed = False

    def fetch_config(self) -> CameraConfig:
        attempts = 0
        delay = 1.0
        while True:
            attempts += 1
            try:
                config = self._client.get_config()
                self.log.info(
                    "设备配置：教室=%s(%s) 座位数=%s 建议上报间隔=%ss 数据过期=%ss",
                    config.room_no,
                    config.classroom_id,
                    config.seat_count,
                    config.report_interval_seconds,
                    config.stale_after_seconds,
                )
                self._config = config
                if self.settings.report_interval_seconds > 0:
                    self._report_interval = max(
                        self.settings.inference_interval_seconds,
                        self.settings.report_interval_seconds,
                    )
                else:
                    self._report_interval = max(
                        self.settings.inference_interval_seconds,
                        config.report_interval_seconds,
                    )
                return config
            except (DeviceAuthError, ValidationError):
                raise
            except (TransportError, ApiError) as exc:
                if attempts >= 6:
                    raise FatalCameraError(f"获取设备配置失败：{exc}") from exc
                self.log.warning("获取配置失败，第 %s 次，%ss 后重试：%s", attempts, delay, exc)
                self.sleep(delay)
                delay = min(delay * 2, 30.0)

    def run(self) -> int:
        config = self.fetch_config()
        assert self._config is not None
        self._detector = self._detector or build_detector(self.settings)
        self._source = self._source or open_source(self.settings.camera_source_arg())

        self._dispatcher = ReportDispatcher(
            self._client,
            retry_max=self.settings.report_retry_max,
            backoff_seconds=self.settings.report_backoff_seconds,
            queue_limit=self.settings.report_queue_limit,
        )
        self._dispatcher.start()
        self._csv = OccupancyCsvLogger(
            self.settings.csv_log,
            max_bytes=self.settings.csv_max_bytes,
            backups=self.settings.csv_backups,
        )
        tracker = IouCenterTracker(
            iou_threshold=self.settings.track_iou_threshold,
            center_distance_ratio=self.settings.track_center_distance_ratio,
            timeout_seconds=self.settings.track_timeout_seconds,
            min_hits=self.settings.min_hits_to_confirm,
        )
        pipeline = OccupancyPipeline(self._detector, tracker, config.seat_count)

        sequence_store = SequenceStore(self.settings.state_file)
        self.log.info(
            "摄像头客户端启动：source=%s detector=%s mode=%s reportInterval=%.1fs",
            sanitize_source_label(self.settings.source),
            self.settings.detector,
            self.settings.source_mode,
            self._report_interval,
        )

        last_report_at: float | None = None
        last_config_refresh = self.clock()
        frames_processed = 0
        next_tick = self.clock()
        try:
            while True:
                wait = next_tick - self.clock()
                if wait > 0:
                    self.sleep(wait)
                next_tick = self.clock() + self.settings.inference_interval_seconds
                frame = self._source.read()
                if frame is None:
                    if not getattr(self._source, "is_live", True):
                        self.log.info("视频文件读取结束")
                        break
                    self.log.warning("摄像头读取失败，停止上报并尝试重连")
                    if not self._reconnect_source():
                        break
                    continue

                began = self.clock()
                result = pipeline.process(frame, self.wall_clock(), began)
                # collectedAt 应为推理完成时间；检测只占几十毫秒，这里再取一次时间。
                result.sample = OccupancySample.create(
                    result.sample.head_count, result.sample.seat_count, self.wall_clock()
                )
                frames_processed += 1

                if self._preview_enabled:
                    self._show_preview(frame, result, config.room_no)

                due = last_report_at is None or (self.clock() - last_report_at) >= self._report_interval
                if due and self._dispatcher.fatal_error is None:
                    payload = build_report_payload(
                        result.sample,
                        classroom_id=config.classroom_id,
                        device_id=self.settings.device_id,
                        sequence=sequence_store.next(),
                        source=self.settings.source_mode,
                    )
                    self._dispatcher.submit(payload)
                    try:
                        self._csv.append(
                            result.sample.collected_at,
                            result.sample.head_count,
                            result.sample.occupancy_rate,
                        )
                    except OSError as exc:
                        self.log.error("本地 CSV 写入失败（不影响上报）：%s", exc)
                    self.log.info(
                        "采样本帧：headCount=%s seatCount=%s occupancyRate=%.2f%% source=%s",
                        result.sample.head_count,
                        result.sample.seat_count,
                        float(result.sample.occupancy_rate),
                        self.settings.source_mode,
                    )
                    last_report_at = self.clock()

                if self._dispatcher.fatal_error is not None:
                    self.log.error("设备鉴权失败，退出上报循环")
                    return 2

                if (
                    self.settings.config_refresh_seconds > 0
                    and self.clock() - last_config_refresh >= self.settings.config_refresh_seconds
                ):
                    self._refresh_config(pipeline)
                    last_config_refresh = self.clock()

                if self.max_frames is not None and frames_processed >= self.max_frames:
                    self.log.info("达到测试帧数上限 %s，退出", self.max_frames)
                    break
        except KeyboardInterrupt:
            self.log.info("收到 Ctrl+C，准备退出")
        finally:
            self._shutdown()
        return 0

    def _show_preview(self, frame: Any, result: Any, room_no: str) -> None:
        try:
            import cv2
        except ImportError:
            self._preview_enabled = False
            self.log.warning("未安装 opencv-python，无法显示本地预览")
            return
        canvas = draw_overlay(
            frame,
            result,
            room_no=room_no,
            source_mode=self.settings.source_mode,
            min_hits=self.settings.min_hits_to_confirm,
        )
        cv2.imshow("AI Camera - local only (not recorded)", canvas)
        if cv2.waitKey(1) & 0xFF == ord("q"):
            raise KeyboardInterrupt

    def _refresh_config(self, pipeline: OccupancyPipeline) -> None:
        try:
            config = self._client.get_config()
        except (TransportError, ApiError) as exc:
            self.log.warning("刷新配置失败，继续使用旧配置：%s", exc)
            return
        except (DeviceAuthError, ValidationError) as exc:
            self.log.error("刷新配置被拒绝：%s", exc)
            return
        if config.seat_count != pipeline.seat_count:
            self.log.info("座位数已更新：%s -> %s", pipeline.seat_count, config.seat_count)
            pipeline.set_seat_count(config.seat_count)
        self._config = config

    def _reconnect_source(self) -> bool:
        assert self._source is not None
        self._source.close()
        while True:
            self.sleep(self.settings.camera_reconnect_seconds)
            try:
                self._source = open_source(self.settings.camera_source_arg())
                self.log.info("摄像头重连成功")
                return True
            except Exception as exc:
                self.log.error("摄像头重连失败：%s", exc)

    def _shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._dispatcher is not None:
            self._dispatcher.stop(flush_timeout=15.0)
            if self._dispatcher.fatal_error is not None:
                self.log.error("上报线程因鉴权失败停止：%s", self._dispatcher.fatal_error)
        if self._detector is not None:
            self._detector.close()
        if self._source is not None:
            self._source.close()
        if self._preview_enabled:
            try:
                import cv2

                cv2.destroyAllWindows()
            except ImportError:
                pass
        self.log.info(
            "客户端已停止：sent=%s dropped=%s attempts=%s",
            getattr(self._dispatcher, "sent_count", 0),
            getattr(self._dispatcher, "dropped_count", 0),
            getattr(self._dispatcher, "attempt_count", 0),
        )

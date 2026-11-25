"""单帧处理流水线：检测 -> 跟踪 -> 人数/占用率。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import numpy as np

from .detector import Detector
from .occupancy import OccupancySample, compute_occupancy_rate
from .tracking import Detection, IouCenterTracker, Track


@dataclass
class FrameResult:
    sample: OccupancySample
    tracks: list[Track]
    detections: list[Detection]


class OccupancyPipeline:
    def __init__(self, detector: Detector, tracker: IouCenterTracker, seat_count: int) -> None:
        if seat_count <= 0:
            raise ValueError("seat_count 必须大于 0")
        self.detector = detector
        self.tracker = tracker
        self._seat_count = int(seat_count)

    @property
    def seat_count(self) -> int:
        return self._seat_count

    def set_seat_count(self, seat_count: int) -> None:
        if seat_count <= 0:
            raise ValueError("seat_count 必须大于 0")
        self._seat_count = int(seat_count)

    def process(self, frame_bgr: np.ndarray, collected_at: datetime, monotonic_now: float) -> FrameResult:
        height, width = frame_bgr.shape[:2]
        detections = self.detector.detect(frame_bgr)
        self.tracker.update(detections, monotonic_now, frame_size=(width, height))
        head_count = self.tracker.confirmed_count(monotonic_now)
        sample = OccupancySample.create(head_count, self._seat_count, collected_at)
        return FrameResult(sample=sample, tracks=list(self.tracker.tracks), detections=detections)


def draw_overlay(
    frame_bgr: np.ndarray,
    result: FrameResult,
    *,
    room_no: str = "",
    source_mode: str = "REAL",
    min_hits: int = 1,
) -> np.ndarray:
    """只在内存中绘制预览，不写入磁盘，不上传。"""
    try:
        import cv2
    except ImportError:
        return frame_bgr
    canvas = frame_bgr.copy()
    for track in result.tracks:
        if track.hits < 1:
            continue
        x1, y1, x2, y2 = (int(round(value)) for value in (track.box.x1, track.box.y1, track.box.x2, track.box.y2))
        confirmed = track.is_confirmed(min_hits)
        color = (0, 200, 0) if confirmed else (0, 180, 255)
        cv2.rectangle(canvas, (x1, y1), (x2, y2), color, 2)
        cv2.putText(
            canvas,
            f"#{track.track_id} {track.confidence:.2f}",
            (x1, max(12, y1 - 6)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            color,
            1,
            cv2.LINE_AA,
        )
    sample = result.sample
    label = f"{room_no + ' ' if room_no else ''}{sample.head_count}/{sample.seat_count} = {sample.occupancy_rate:.2f}% [{source_mode}]"
    cv2.putText(canvas, label, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2, cv2.LINE_AA)
    return canvas


def occupancy_preview_text(head_count: int, seat_count: int) -> str:
    rate = compute_occupancy_rate(head_count, seat_count)
    return f"{head_count}/{seat_count} = {rate:.2f}%"

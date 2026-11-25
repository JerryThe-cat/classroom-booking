"""不依赖人脸特征的人员跟踪。

算法：
1. 每一帧检测人员/人头框；
2. 用 IoU 或中心点距离与已有轨迹做一对一关联；
3. 连续命中达到 min_hits 才确认；
4. 超过 track_timeout 未再出现才删除；
5. 当前人数 = 已确认且未超时的轨迹数。

不使用人脸 embedding、身份相似度或任何生物特征。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Sequence


@dataclass(frozen=True)
class Detection:
    x1: float
    y1: float
    x2: float
    y2: float
    confidence: float = 1.0
    class_id: int = 0

    @classmethod
    def from_xywh(cls, x: float, y: float, w: float, h: float, confidence: float = 1.0, class_id: int = 0) -> "Detection":
        return cls(x, y, x + w, y + h, confidence, class_id)

    @property
    def width(self) -> float:
        return max(0.0, self.x2 - self.x1)

    @property
    def height(self) -> float:
        return max(0.0, self.y2 - self.y1)

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x1 + self.x2) / 2.0, (self.y1 + self.y2) / 2.0)

    def is_valid(self) -> bool:
        return self.width > 1 and self.height > 1

    def iou(self, other: "Detection") -> float:
        inter_x1 = max(self.x1, other.x1)
        inter_y1 = max(self.y1, other.y1)
        inter_x2 = min(self.x2, other.x2)
        inter_y2 = min(self.y2, other.y2)
        inter_w = max(0.0, inter_x2 - inter_x1)
        inter_h = max(0.0, inter_y2 - inter_y1)
        intersection = inter_w * inter_h
        union = self.area + other.area - intersection
        return intersection / union if union > 0 else 0.0

    def clipped(self, frame_width: int, frame_height: int) -> "Detection":
        return Detection(
            max(0.0, min(self.x1, frame_width)),
            max(0.0, min(self.y1, frame_height)),
            max(0.0, min(self.x2, frame_width)),
            max(0.0, min(self.y2, frame_height)),
            self.confidence,
            self.class_id,
        )


@dataclass
class Track:
    track_id: int
    box: Detection
    first_seen: float
    last_seen: float
    hits: int = 1
    misses: int = 0
    confidence: float = 1.0

    def update(self, box: Detection, timestamp: float) -> None:
        self.box = box
        self.last_seen = timestamp
        self.hits += 1
        self.misses = 0
        self.confidence = box.confidence

    @property
    def center(self) -> tuple[float, float]:
        return self.box.center

    def is_confirmed(self, min_hits: int) -> bool:
        return self.hits >= min_hits


class IouCenterTracker:
    def __init__(
        self,
        *,
        iou_threshold: float = 0.3,
        center_distance_ratio: float = 0.25,
        timeout_seconds: float = 8.0,
        min_hits: int = 2,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds 必须大于 0")
        if min_hits < 1:
            raise ValueError("min_hits 至少为 1")
        self.iou_threshold = iou_threshold
        self.center_distance_ratio = center_distance_ratio
        self.timeout_seconds = timeout_seconds
        self.min_hits = min_hits
        self._tracks: list[Track] = []
        self._next_id = 1

    @property
    def tracks(self) -> Sequence[Track]:
        return tuple(self._tracks)

    def prune(self, timestamp: float) -> None:
        self._tracks = [
            track for track in self._tracks if timestamp - track.last_seen <= self.timeout_seconds
        ]

    def update(
        self,
        detections: Iterable[Detection],
        timestamp: float,
        *,
        frame_size: tuple[int, int] | None = None,
    ) -> list[Track]:
        self.prune(timestamp)
        valid = [det for det in detections if det.is_valid()]

        candidates: list[tuple[float, int, int]] = []
        for track in self._tracks:
            for index, detection in enumerate(valid):
                score = self._association_score(track.box, detection, frame_size)
                if score is not None:
                    candidates.append((score, track.track_id, index))
        # 贪心一对一匹配：分数高的边先占用轨迹和检测框。
        candidates.sort(key=lambda item: item[0], reverse=True)

        matched_track_ids: set[int] = set()
        matched_detections: set[int] = set()
        track_by_id = {track.track_id: track for track in self._tracks}
        for _score, track_id, detection_index in candidates:
            if track_id in matched_track_ids or detection_index in matched_detections:
                continue
            track = track_by_id[track_id]
            track.update(valid[detection_index], timestamp)
            matched_track_ids.add(track_id)
            matched_detections.add(detection_index)

        for track in self._tracks:
            if track.track_id not in matched_track_ids:
                track.misses += 1

        for index, detection in enumerate(valid):
            if index in matched_detections:
                continue
            self._tracks.append(
                Track(
                    track_id=self._next_id,
                    box=detection,
                    first_seen=timestamp,
                    last_seen=timestamp,
                    hits=1,
                    confidence=detection.confidence,
                )
            )
            self._next_id += 1

        return list(self._tracks)

    def confirmed_count(self, timestamp: float | None = None) -> int:
        if timestamp is not None:
            self.prune(timestamp)
        return sum(1 for track in self._tracks if track.is_confirmed(self.min_hits))

    def active_snapshot(self, timestamp: float | None = None) -> list[dict[str, float | int]]:
        """仅用于本地调试，不含任何身份信息。"""
        if timestamp is not None:
            self.prune(timestamp)
        return [
            {
                "track_id": track.track_id,
                "hits": track.hits,
                "misses": track.misses,
                "confidence": round(track.confidence, 4),
                "x1": round(track.box.x1, 2),
                "y1": round(track.box.y1, 2),
                "x2": round(track.box.x2, 2),
                "y2": round(track.box.y2, 2),
            }
            for track in self._tracks
        ]

    def _association_score(
        self,
        track_box: Detection,
        detection: Detection,
        frame_size: tuple[int, int] | None,
    ) -> float | None:
        iou = track_box.iou(detection)
        if iou >= self.iou_threshold:
            return 1.0 + iou

        if self.center_distance_ratio <= 0:
            return None
        track_cx, track_cy = track_box.center
        det_cx, det_cy = detection.center
        distance = math.hypot(det_cx - track_cx, det_cy - track_cy)

        reference = max(math.sqrt(track_box.area), math.sqrt(detection.area), 1.0)
        if frame_size:
            frame_diagonal = math.hypot(frame_size[0], frame_size[1])
            # 距离上限同时受框大小和画面尺寸约束，避免跨半个画面误配。
            max_distance = min(self.center_distance_ratio * reference, 0.15 * frame_diagonal)
        else:
            max_distance = self.center_distance_ratio * reference
        if distance > max_distance:
            return None

        track_area = max(track_box.area, 1.0)
        det_area = max(detection.area, 1.0)
        area_ratio = det_area / track_area
        if not 0.25 <= area_ratio <= 4.0:
            return None
        return max(0.01, 1.0 - distance / max_distance) * 0.5

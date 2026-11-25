"""人数、座位数与占用率计算，以及上报报文构造。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from .timeutil import to_iso

TWO_PLACES = Decimal("0.01")


def compute_occupancy_rate(head_count: int, seat_count: int) -> Decimal:
    """occupancyRate = headCount / seatCount * 100，四舍五入保留两位小数。"""
    if head_count < 0:
        raise ValueError("head_count 不能为负数")
    if seat_count <= 0:
        raise ValueError("seat_count 必须大于 0")
    rate = (Decimal(head_count) * Decimal(100) / Decimal(seat_count)).quantize(
        TWO_PLACES, rounding=ROUND_HALF_UP
    )
    return rate


@dataclass(frozen=True)
class OccupancySample:
    head_count: int
    seat_count: int
    occupancy_rate: Decimal
    collected_at: datetime

    @classmethod
    def create(cls, head_count: int, seat_count: int, collected_at: datetime) -> "OccupancySample":
        return cls(
            head_count=int(head_count),
            seat_count=int(seat_count),
            occupancy_rate=compute_occupancy_rate(head_count, seat_count),
            collected_at=collected_at,
        )

    def public_summary(self) -> dict[str, Any]:
        return {
            "headCount": self.head_count,
            "seatCount": self.seat_count,
            "occupancyRate": float(self.occupancy_rate),
            "collectedAt": to_iso(self.collected_at),
        }


def build_report_payload(
    sample: OccupancySample,
    *,
    classroom_id: int,
    device_id: str,
    sequence: int,
    source: str,
) -> dict[str, Any]:
    if sequence <= 0:
        raise ValueError("sequence 必须为正整数")
    if source not in {"REAL", "SIMULATED"}:
        raise ValueError("source 只能为 REAL 或 SIMULATED")
    return {
        "classroomId": int(classroom_id),
        "deviceId": device_id,
        "headCount": sample.head_count,
        "occupancyRate": float(sample.occupancy_rate),
        "collectedAt": to_iso(sample.collected_at),
        "source": source,
        "sequence": int(sequence),
    }

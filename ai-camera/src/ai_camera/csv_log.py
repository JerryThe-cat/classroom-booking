"""本地人数日志。

按隐私约束，CSV 只允许三列：采集时间、人数、占用率。
不写设备 ID、教室、图像路径、人脸特征或任何身份字段。
"""

from __future__ import annotations

import csv
import os
import threading
from decimal import Decimal
from pathlib import Path

from .timeutil import to_iso

HEADER = ["collected_at", "head_count", "occupancy_rate"]


class OccupancyCsvLogger:
    def __init__(self, path: Path, *, max_bytes: int = 5_000_000, backups: int = 3) -> None:
        self.path = Path(path)
        self.max_bytes = max(1_000, int(max_bytes))
        self.backups = max(0, int(backups))
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists() or self.path.stat().st_size == 0:
            self._write_header()

    def append(self, collected_at, head_count: int, occupancy_rate: Decimal) -> None:
        with self._lock:
            self._rotate_if_needed()
            with self.path.open("a", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(
                    [to_iso(collected_at), int(head_count), f"{Decimal(occupancy_rate):.2f}"]
                )

    def _write_header(self) -> None:
        with self.path.open("w", encoding="utf-8", newline="") as handle:
            csv.writer(handle).writerow(HEADER)

    def _rotate_if_needed(self) -> None:
        try:
            if self.path.stat().st_size < self.max_bytes:
                return
        except OSError:
            return
        if self.backups == 0:
            self.path.unlink(missing_ok=True)
            self._write_header()
            return
        oldest = self.path.with_name(f"{self.path.name}.{self.backups}")
        if oldest.exists():
            oldest.unlink()
        for index in range(self.backups - 1, 0, -1):
            source = self.path.with_name(f"{self.path.name}.{index}")
            if source.exists():
                os.replace(source, self.path.with_name(f"{self.path.name}.{index + 1}"))
        os.replace(self.path, self.path.with_name(f"{self.path.name}.1"))
        self._write_header()

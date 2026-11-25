"""设备内单调递增的上报序号。

- 序号持久化到本地 JSON 文件，进程重启后继续递增；
- 状态文件丢失时用当前毫秒时间戳作为起点，避免与历史序号重复；
- 每次分配序号立即落盘，宁可跳号也不重复。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path

logger = logging.getLogger("ai_camera.sequence")


class SequenceStore:
    def __init__(
        self,
        path: Path,
        *,
        initial_base: int | None = None,
    ) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._last = self._load()
        if self._last is None:
            base = initial_base if initial_base is not None else int(time.time() * 1000)
            self._last = int(base)
            self._persist()

    @property
    def last(self) -> int:
        with self._lock:
            return self._last

    def next(self) -> int:
        with self._lock:
            self._last += 1
            self._persist()
            return self._last

    def _load(self) -> int | None:
        if not self.path.exists():
            return None
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            value = int(data["lastSequence"])
            if value <= 0:
                raise ValueError("lastSequence 必须为正整数")
            return value
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            logger.warning("序号状态文件不可用，将重新建立：%s", exc)
            return None

    def _persist(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"lastSequence": self._last}, ensure_ascii=False)
        temp_path = self.path.with_name(f".{self.path.name}.tmp")
        try:
            with temp_path.open("w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        finally:
            if temp_path.exists():
                try:
                    temp_path.unlink()
                except OSError:
                    pass

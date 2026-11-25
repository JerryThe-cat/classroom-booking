"""视频帧来源。

生产使用 OpenCV 读取本地 USB 摄像头、RTSP 或视频文件；
测试使用 ListFrameSource / SyntheticFrameSource，不依赖 OpenCV。
"""

from __future__ import annotations

import logging
import os
import time
from typing import Iterator, Protocol

import numpy as np

from .settings import sanitize_source_label

logger = logging.getLogger("ai_camera.video")


class FrameSource(Protocol):
    def read(self) -> np.ndarray | None: ...

    def close(self) -> None: ...

    @property
    def description(self) -> str: ...


class OpenCvFrameSource:
    def __init__(self, source: int | str) -> None:
        self.source = source
        self._capture = None
        self._backend_name = ""

    @property
    def description(self) -> str:
        if isinstance(self.source, int):
            return f"camera:{self.source}"
        return sanitize_source_label(str(self.source))

    @property
    def is_live(self) -> bool:
        if isinstance(self.source, int):
            return True
        return str(self.source).lower().startswith(("rtsp://", "rtmp://", "http://", "https://"))

    def open(self) -> None:
        try:
            import cv2
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError("未安装 opencv-python，请执行：pip install -r requirements.txt") from exc

        if isinstance(self.source, int):
            if os.name == "nt":
                candidates = [(cv2.CAP_DSHOW, "DSHOW"), (cv2.CAP_MSMF, "MSMF"), (cv2.CAP_ANY, "ANY")]
            else:
                candidates = [(cv2.CAP_ANY, "ANY")]
        elif str(self.source).lower().startswith(("rtsp://", "rtmp://", "http://", "https://")):
            candidates = [(cv2.CAP_FFMPEG, "FFMPEG"), (cv2.CAP_ANY, "ANY")]
        else:
            candidates = [(cv2.CAP_ANY, "ANY")]

        tried: list[str] = []
        for backend, backend_name in candidates:
            tried.append(backend_name)
            capture = cv2.VideoCapture(self.source, backend)
            try:
                capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            except Exception:
                pass
            if capture.isOpened():
                self._capture = capture
                self._backend_name = backend_name
                logger.info("视频源已打开：%s（后端 %s）", self.description, backend_name)
                return
            capture.release()
        raise RuntimeError(f"无法打开视频源：{self.description}（尝试后端：{', '.join(tried)}）")

    def read(self) -> np.ndarray | None:
        if self._capture is None:
            return None
        ok, frame = self._capture.read()
        if not ok or frame is None:
            return None
        return frame

    def close(self) -> None:
        if self._capture is not None:
            self._capture.release()
            self._capture = None
            logger.info("视频源已释放：%s（后端 %s）", self.description, self._backend_name)


class ListFrameSource:
    """测试用：依次返回给定帧，结束后返回 None。"""

    def __init__(self, frames: list[np.ndarray], *, repeat: bool = False) -> None:
        self._frames = frames
        self._repeat = repeat
        self._index = 0
        self.closed = False

    @property
    def description(self) -> str:
        return "test:list"

    @property
    def is_live(self) -> bool:
        return False

    def read(self) -> np.ndarray | None:
        if self.closed or not self._frames:
            return None
        if self._index >= len(self._frames):
            if not self._repeat:
                return None
            self._index = 0
        frame = self._frames[self._index]
        self._index += 1
        return frame

    def close(self) -> None:
        self.closed = True


class SyntheticFrameSource:
    """生成空白帧，仅用于无摄像头环境下的联调。"""

    def __init__(self, width: int = 640, height: int = 480, fps: float = 2.0) -> None:
        self.width = width
        self.height = height
        self.interval = 1.0 / max(fps, 0.1)
        self._last = 0.0
        self.closed = False

    @property
    def description(self) -> str:
        return "synthetic:blank"

    @property
    def is_live(self) -> bool:
        return False

    def read(self) -> np.ndarray | None:
        if self.closed:
            return None
        now = time.monotonic()
        if now - self._last < self.interval:
            time.sleep(max(0.0, self.interval - (now - self._last)))
        self._last = time.monotonic()
        return np.zeros((self.height, self.width, 3), dtype=np.uint8)

    def close(self) -> None:
        self.closed = True


def open_source(value: int | str) -> OpenCvFrameSource:
    source = OpenCvFrameSource(value)
    source.open()
    return source


def iterate_frames(source: FrameSource, limit: int | None = None) -> Iterator[np.ndarray]:
    count = 0
    while limit is None or count < limit:
        frame = source.read()
        if frame is None:
            break
        count += 1
        yield frame

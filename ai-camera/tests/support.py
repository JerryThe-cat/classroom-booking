"""测试辅助。

不使用 tempfile.mkdtemp：在部分受限 Windows 环境中，该函数创建的目录
会被安全策略拒绝写入。这里用普通 mkdir + UUID，行为更可控。
"""

from __future__ import annotations

import os
import shutil
import tempfile
import uuid
from pathlib import Path


def temp_dir() -> Path:
    root = Path(os.environ.get("AI_CAMERA_TEST_TMP") or tempfile.gettempdir())
    path = root / f"ai-camera-test-{uuid.uuid4().hex}"
    path.mkdir(parents=True, exist_ok=False)
    return path


def cleanup(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)

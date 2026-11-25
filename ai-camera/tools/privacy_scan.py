#!/usr/bin/env python3
"""静态隐私检查：摄像头端源码中不得出现人脸识别或画面落盘调用。

仅扫描 src/ 下的 Python 代码，不扫描文档中的说明文字。
"""

from __future__ import annotations

import sys
from pathlib import Path

FORBIDDEN = [
    "SFace",
    "sface",
    "face_recognition",
    "insightface",
    "facenet",
    "face_embedding",
    "cv2.imwrite",
    "cv2.VideoWriter",
    "imwrite(",
    "VideoWriter(",
    "torch.save",
    "pickle.dump",
]


def main() -> int:
    root = Path(__file__).resolve().parents[1] / "src"
    problems: list[str] = []
    files = sorted(root.rglob("*.py"))
    for path in files:
        text = path.read_text(encoding="utf-8")
        for marker in FORBIDDEN:
            if marker in text:
                problems.append(f"{path.relative_to(root)}: 发现禁用标记 {marker!r}")
    print(f"扫描 {len(files)} 个 Python 文件。")
    if problems:
        for problem in problems:
            print("FAIL", problem)
        return 1
    print("PASS：未发现人脸识别库、人脸特征或画面/视频写入调用。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

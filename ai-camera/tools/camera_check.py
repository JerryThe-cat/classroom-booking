#!/usr/bin/env python3
"""USB 摄像头本地体检：打开摄像头 -> YOLO 检测 -> 跟踪 -> 打印人数。

不连接后端、不保存图片/视频、不上传任何内容。
用于确认摄像头可见、模型可加载、检测和跟踪是否正常。

示例：
  python tools/camera_check.py --camera 0 --detector opencv --frames 30
  python tools/camera_check.py --camera 0 --detector onnx --model models/yolov8n.onnx
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ai_camera.detector import (  # noqa: E402
    DetectorError,
    OnnxYoloDetector,
    OpenCvDnnYoloDetector,
    UltralyticsYoloDetector,
)
from ai_camera.tracking import IouCenterTracker  # noqa: E402
from ai_camera.video import open_source  # noqa: E402


def build_detector(name: str, model_path: Path, conf: float, iou: float):
    if name == "onnx":
        return OnnxYoloDetector(model_path, confidence_threshold=conf, nms_iou_threshold=iou)
    if name == "ultralytics":
        return UltralyticsYoloDetector(model_path, confidence_threshold=conf, nms_iou_threshold=iou)
    return OpenCvDnnYoloDetector(model_path, confidence_threshold=conf, nms_iou_threshold=iou)


def main() -> int:
    parser = argparse.ArgumentParser(description="USB 摄像头本地体检（不保存画面）")
    parser.add_argument("--camera", default="0", help="摄像头编号、视频文件或 RTSP")
    parser.add_argument("--model", default="models/yolov8n.onnx", help="YOLO ONNX 模型路径")
    parser.add_argument("--detector", choices=["onnx", "opencv", "ultralytics"], default="opencv")
    parser.add_argument("--frames", type=int, default=24, help="读取帧数")
    parser.add_argument("--interval", type=float, default=0.25, help="抽帧间隔（秒）")
    parser.add_argument("--conf", type=float, default=0.35, help="置信度阈值")
    parser.add_argument("--iou", type=float, default=0.45, help="NMS IoU 阈值")
    parser.add_argument("--min-hits", type=int, default=2, help="确认轨迹所需连续命中数")
    parser.add_argument("--track-timeout", type=float, default=3.0, help="轨迹超时（秒）")
    parser.add_argument("--json", action="store_true", help="输出 JSON 汇总")
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    model_path = Path(args.model)
    if not model_path.is_absolute():
        model_path = root / model_path
    source = int(args.camera) if str(args.camera).isdigit() else args.camera

    try:
        source_handle = open_source(source)
        detector = build_detector(args.detector, model_path, args.conf, args.iou)
    except (DetectorError, RuntimeError) as exc:
        print(f"启动失败：{exc}", file=sys.stderr)
        return 3

    tracker = IouCenterTracker(
        iou_threshold=0.3,
        center_distance_ratio=0.25,
        timeout_seconds=args.track_timeout,
        min_hits=args.min_hits,
    )
    counts: list[int] = []
    det_counts: list[int] = []
    confidences: list[float] = []
    infer_times: list[float] = []
    try:
        for index in range(args.frames):
            frame = source_handle.read()
            if frame is None:
                print(f"第 {index} 帧读取失败", file=sys.stderr)
                return 4
            now = time.monotonic()
            started = time.perf_counter()
            detections = detector.detect(frame)
            infer_times.append((time.perf_counter() - started) * 1000.0)
            tracker.update(detections, now, frame_size=(frame.shape[1], frame.shape[0]))
            count = tracker.confirmed_count(now)
            counts.append(count)
            det_counts.append(len(detections))
            confidences.extend(detection.confidence for detection in detections)
            print(
                f"frame={index:03d} detections={len(detections)} confirmed={count} "
                f"infer={infer_times[-1]:.1f}ms "
                f"max_conf={max((d.confidence for d in detections), default=0):.3f}"
            )
            time.sleep(max(0.0, args.interval))
    finally:
        detector.close()
        source_handle.close()

    summary = {
        "frames": len(counts),
        "minCount": min(counts, default=0),
        "maxCount": max(counts, default=0),
        "finalCount": counts[-1] if counts else 0,
        "maxDetections": max(det_counts, default=0),
        "maxConfidence": round(max(confidences, default=0), 4),
        "avgInferMs": round(sum(infer_times) / len(infer_times), 1) if infer_times else 0,
        "source": str(args.camera),
        "detector": args.detector,
        "model": model_path.name,
    }
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print("SUMMARY", json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

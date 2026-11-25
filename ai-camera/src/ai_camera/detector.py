"""YOLO 人员/人头检测器。

支持三种后端：
- onnx：onnxruntime + YOLOv8/v11 导出的 ONNX 模型，适合边缘设备；
- ultralytics：本机安装 ultralytics 时直接加载 .pt；
- mock：仅用于自动化测试和演示，必须显式标记 SIMULATED。

检测结果只有边框和置信度，不裁剪人脸、不提取 embedding、不保存图片。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Iterable, Protocol, Sequence

import numpy as np

from .settings import Settings
from .tracking import Detection

logger = logging.getLogger("ai_camera.detector")


class DetectorError(RuntimeError):
    pass


class Detector(Protocol):
    def detect(self, frame_bgr: np.ndarray) -> list[Detection]: ...

    def close(self) -> None: ...


def _letterbox(image_bgr: np.ndarray, size: int = 640) -> tuple[np.ndarray, float, int, int]:
    from PIL import Image

    height, width = image_bgr.shape[:2]
    if height <= 0 or width <= 0:
        raise DetectorError("输入帧尺寸无效")
    scale = min(size / width, size / height)
    new_width = max(1, int(round(width * scale)))
    new_height = max(1, int(round(height * scale)))
    rgb = image_bgr[:, :, ::-1]
    resized = np.asarray(Image.fromarray(rgb).resize((new_width, new_height), Image.BILINEAR))
    canvas = np.full((size, size, 3), 114, dtype=np.uint8)
    pad_x = (size - new_width) // 2
    pad_y = (size - new_height) // 2
    canvas[pad_y : pad_y + new_height, pad_x : pad_x + new_width] = resized
    blob = canvas.transpose(2, 0, 1)[None].astype(np.float32) / 255.0
    return blob, scale, pad_x, pad_y


def _nms(boxes: np.ndarray, scores: np.ndarray, iou_threshold: float) -> list[int]:
    if len(boxes) == 0:
        return []
    order = scores.argsort()[::-1]
    keep: list[int] = []
    while order.size > 0:
        current = int(order[0])
        keep.append(current)
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = np.maximum(boxes[current, 0], boxes[rest, 0])
        yy1 = np.maximum(boxes[current, 1], boxes[rest, 1])
        xx2 = np.minimum(boxes[current, 2], boxes[rest, 2])
        yy2 = np.minimum(boxes[current, 3], boxes[rest, 3])
        inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
        area_current = (boxes[current, 2] - boxes[current, 0]) * (boxes[current, 3] - boxes[current, 1])
        area_rest = (boxes[rest, 2] - boxes[rest, 0]) * (boxes[rest, 3] - boxes[rest, 1])
        union = area_current + area_rest - inter
        iou = np.where(union > 0, inter / union, 0.0)
        order = rest[iou <= iou_threshold]
    return keep


def _decode_yolo_output(
    prediction: np.ndarray,
    *,
    scale: float,
    pad_x: int,
    pad_y: int,
    frame_width: int,
    frame_height: int,
    person_classes: Sequence[int],
    confidence_threshold: float,
    nms_iou_threshold: float,
) -> list[Detection]:
    if prediction.ndim == 3:
        prediction = prediction[0]
    if prediction.ndim != 2:
        raise DetectorError(f"无法解析模型输出形状：{prediction.shape}")
    if prediction.shape[0] < prediction.shape[1]:
        prediction = prediction.T
    if prediction.shape[1] < 5:
        raise DetectorError(f"模型输出列数不足：{prediction.shape}")

    boxes_all = prediction[:, :4]
    class_scores = prediction[:, 4:]
    if class_scores.shape[1] == 0:
        return []
    selected_boxes: list[list[float]] = []
    selected_scores: list[float] = []
    selected_classes: list[int] = []
    for class_id in person_classes:
        if class_id >= class_scores.shape[1]:
            continue
        scores = class_scores[:, class_id]
        mask = scores >= confidence_threshold
        if not np.any(mask):
            continue
        cxcywh = boxes_all[mask]
        xyxy = np.empty_like(cxcywh)
        xyxy[:, 0] = cxcywh[:, 0] - cxcywh[:, 2] / 2
        xyxy[:, 1] = cxcywh[:, 1] - cxcywh[:, 3] / 2
        xyxy[:, 2] = cxcywh[:, 0] + cxcywh[:, 2] / 2
        xyxy[:, 3] = cxcywh[:, 1] + cxcywh[:, 3] / 2
        xyxy[:, [0, 2]] = (xyxy[:, [0, 2]] - pad_x) / scale
        xyxy[:, [1, 3]] = (xyxy[:, [1, 3]] - pad_y) / scale
        selected_boxes.extend(xyxy.tolist())
        selected_scores.extend(scores[mask].astype(float).tolist())
        selected_classes.extend([class_id] * int(mask.sum()))

    if not selected_boxes:
        return []
    boxes = np.asarray(selected_boxes, dtype=np.float32)
    scores = np.asarray(selected_scores, dtype=np.float32)
    keep = _nms(boxes, scores, nms_iou_threshold)
    detections: list[Detection] = []
    for index in keep:
        x1, y1, x2, y2 = boxes[index]
        detection = Detection(
            float(x1),
            float(y1),
            float(x2),
            float(y2),
            float(scores[index]),
            int(selected_classes[index]),
        ).clipped(frame_width, frame_height)
        if detection.is_valid():
            detections.append(detection)
    return detections


class OnnxYoloDetector:
    """ONNX Runtime 推理。模型输出按 YOLOv8/v11 的 (1, 4+nc, N) 格式解析。"""

    def __init__(
        self,
        model_path: Path,
        *,
        confidence_threshold: float = 0.35,
        nms_iou_threshold: float = 0.45,
        person_classes: Sequence[int] = (0,),
        input_size: int = 640,
    ) -> None:
        try:
            import onnxruntime as ort
        except ImportError as exc:  # pragma: no cover - 依赖安装场景
            raise DetectorError(
                "未安装 onnxruntime，请执行：pip install -r requirements.txt"
            ) from exc

        if not Path(model_path).exists():
            raise DetectorError(
                f"模型文件不存在：{model_path}\n"
                "请将 YOLO 人员/人头模型导出为 ONNX，例如：\n"
                "  yolo export model=yolov8n.pt format=onnx imgsz=640\n"
                "然后把文件放到 models/ 目录，或修改 model_path 配置。"
            )
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self._session = ort.InferenceSession(
            str(model_path),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        self._input_name = self._session.get_inputs()[0].name
        self.confidence_threshold = confidence_threshold
        self.nms_iou_threshold = nms_iou_threshold
        self.person_classes = tuple(int(item) for item in person_classes)
        self.input_size = int(input_size)
        logger.info(
            "已加载 ONNX 模型 %s（类别=%s，置信度=%.2f）",
            Path(model_path).name,
            self.person_classes,
            self.confidence_threshold,
        )

    def detect(self, frame_bgr: np.ndarray) -> list[Detection]:
        height, width = frame_bgr.shape[:2]
        blob, scale, pad_x, pad_y = _letterbox(frame_bgr, self.input_size)
        outputs = self._session.run(None, {self._input_name: blob})
        if not outputs:
            return []
        return _decode_yolo_output(
            np.asarray(outputs[0]),
            scale=scale,
            pad_x=pad_x,
            pad_y=pad_y,
            frame_width=width,
            frame_height=height,
            person_classes=self.person_classes,
            confidence_threshold=self.confidence_threshold,
            nms_iou_threshold=self.nms_iou_threshold,
        )

    def close(self) -> None:
        self._session = None  # type: ignore[assignment]


class OpenCvDnnYoloDetector:
    """OpenCV DNN 推理，不需要 onnxruntime，适合只装了 opencv-python 的机器。"""

    def __init__(
        self,
        model_path: Path,
        *,
        confidence_threshold: float = 0.35,
        nms_iou_threshold: float = 0.45,
        person_classes: Sequence[int] = (0,),
        input_size: int = 640,
    ) -> None:
        try:
            import cv2
        except ImportError as exc:  # pragma: no cover
            raise DetectorError("未安装 opencv-python，请执行：pip install -r requirements.txt") from exc
        if not Path(model_path).exists():
            raise DetectorError(
                f"模型文件不存在：{model_path}\n"
                "请将 YOLO 人员/人头模型导出为 ONNX，例如：\n"
                "  yolo export model=yolov8n.pt format=onnx imgsz=640\n"
                "然后把文件放到 models/ 目录，或修改 model_path 配置。"
            )
        self._cv2 = cv2
        try:
            # Windows 项目路径可能包含中文；OpenCV 的 ONNX 文件读取对非 ASCII 路径
            # 不稳定，因此优先把模型读成内存字节再加载。
            model_bytes = np.fromfile(str(model_path), dtype=np.uint8)
            try:
                self._net = cv2.dnn.readNetFromONNX(model_bytes)
            except Exception:
                self._net = cv2.dnn.readNetFromONNX(str(model_path))
            self._net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
        except Exception as exc:
            raise DetectorError(f"无法加载 ONNX 模型：{exc}") from exc
        self.confidence_threshold = confidence_threshold
        self.nms_iou_threshold = nms_iou_threshold
        self.person_classes = tuple(int(item) for item in person_classes)
        self.input_size = int(input_size)
        logger.info(
            "已加载 OpenCV DNN 模型 %s（类别=%s，置信度=%.2f）",
            Path(model_path).name,
            self.person_classes,
            self.confidence_threshold,
        )

    def detect(self, frame_bgr: np.ndarray) -> list[Detection]:
        cv2 = self._cv2
        height, width = frame_bgr.shape[:2]
        scale = min(self.input_size / width, self.input_size / height)
        new_width = max(1, int(round(width * scale)))
        new_height = max(1, int(round(height * scale)))
        resized = cv2.resize(frame_bgr, (new_width, new_height), interpolation=cv2.INTER_LINEAR)
        canvas = np.full((self.input_size, self.input_size, 3), 114, dtype=np.uint8)
        pad_x = (self.input_size - new_width) // 2
        pad_y = (self.input_size - new_height) // 2
        canvas[pad_y : pad_y + new_height, pad_x : pad_x + new_width] = resized
        blob = cv2.dnn.blobFromImage(
            canvas,
            scalefactor=1.0 / 255.0,
            size=(self.input_size, self.input_size),
            mean=None,
            swapRB=True,
            crop=False,
        )
        self._net.setInput(blob)
        output = self._net.forward()
        return _decode_yolo_output(
            np.asarray(output),
            scale=scale,
            pad_x=pad_x,
            pad_y=pad_y,
            frame_width=width,
            frame_height=height,
            person_classes=self.person_classes,
            confidence_threshold=self.confidence_threshold,
            nms_iou_threshold=self.nms_iou_threshold,
        )

    def close(self) -> None:
        self._net = None  # type: ignore[assignment]


class UltralyticsYoloDetector:
    def __init__(
        self,
        model_path: str | Path,
        *,
        confidence_threshold: float = 0.35,
        nms_iou_threshold: float = 0.45,
        person_classes: Sequence[int] = (0,),
        input_size: int = 640,
    ) -> None:
        try:
            from ultralytics import YOLO
        except ImportError as exc:  # pragma: no cover
            raise DetectorError(
                "未安装 ultralytics，请执行：pip install ultralytics"
            ) from exc
        self._model = YOLO(str(model_path))
        self.confidence_threshold = confidence_threshold
        self.nms_iou_threshold = nms_iou_threshold
        self.person_classes = list(int(item) for item in person_classes)
        self.input_size = int(input_size)

    def detect(self, frame_bgr: np.ndarray) -> list[Detection]:
        results = self._model.predict(
            source=frame_bgr,
            conf=self.confidence_threshold,
            iou=self.nms_iou_threshold,
            classes=self.person_classes,
            imgsz=self.input_size,
            verbose=False,
            save=False,
        )
        if not results:
            return []
        boxes = getattr(results[0], "boxes", None)
        if boxes is None:
            return []
        detections: list[Detection] = []
        height, width = frame_bgr.shape[:2]
        for row in boxes:
            x1, y1, x2, y2 = (float(value) for value in row.xyxy[0].tolist())
            confidence = float(row.conf[0]) if row.conf is not None else 1.0
            class_id = int(row.cls[0]) if row.cls is not None else 0
            detection = Detection(x1, y1, x2, y2, confidence, class_id).clipped(width, height)
            if detection.is_valid():
                detections.append(detection)
        return detections

    def close(self) -> None:
        self._model = None  # type: ignore[assignment]


class MockDetector:
    """按脚本返回检测框，仅用于演示/测试；不得用于正式验收数据。"""

    def __init__(self, frames: Iterable[Iterable[Detection]], *, loop: bool = True) -> None:
        self._frames = [list(frame) for frame in frames]
        if not self._frames:
            raise DetectorError("MockDetector 至少需要一帧脚本")
        self._index = 0
        self._loop = loop

    def detect(self, frame_bgr: np.ndarray) -> list[Detection]:
        frame = self._frames[self._index % len(self._frames)]
        self._index += 1
        return list(frame)

    def close(self) -> None:
        pass


def scenario_from_counts(counts: Sequence[int], *, width: int = 640, box_width: int = 40) -> list[list[Detection]]:
    """生成等间距的人员框脚本，用于演示跟踪与上报，不含任何图像。"""
    frames: list[list[Detection]] = []
    for count in counts:
        boxes = []
        for index in range(int(count)):
            x = 20 + index * (box_width + 10)
            boxes.append(Detection.from_xywh(x, 100, box_width, 100, 0.9))
        frames.append(boxes)
    return frames


def build_detector(settings: Settings) -> Detector:
    if settings.detector == "mock":
        return MockDetector(scenario_from_counts([1, 2, 3]), loop=True)
    if settings.detector == "ultralytics":
        assert settings.model_path is not None
        return UltralyticsYoloDetector(
            settings.model_path,
            confidence_threshold=settings.confidence_threshold,
            nms_iou_threshold=settings.nms_iou_threshold,
            person_classes=settings.person_classes,
        )
    if settings.model_path is None:
        raise DetectorError("使用 ONNX 检测器时必须配置 model_path")
    if settings.detector == "opencv":
        return OpenCvDnnYoloDetector(
            settings.model_path,
            confidence_threshold=settings.confidence_threshold,
            nms_iou_threshold=settings.nms_iou_threshold,
            person_classes=settings.person_classes,
        )
    return OnnxYoloDetector(
        settings.model_path,
        confidence_threshold=settings.confidence_threshold,
        nms_iou_threshold=settings.nms_iou_threshold,
        person_classes=settings.person_classes,
    )

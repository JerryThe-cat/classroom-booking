import sys
import types
import unittest
from pathlib import Path

import numpy as np

from ai_camera.detector import DetectorError, OnnxYoloDetector
from support import cleanup, temp_dir


class FakeSessionOptions:
    def __init__(self) -> None:
        self.intra_op_num_threads = 0
        self.inter_op_num_threads = 0


class FakeInput:
    name = "images"


class FakeSession:
    output = None

    def __init__(self, *args, **kwargs) -> None:
        pass

    def get_inputs(self):
        return [FakeInput()]

    def run(self, output_names, input_feed):
        return [FakeSession.output]


def install_fake_onnxruntime() -> None:
    module = types.ModuleType("onnxruntime")
    module.SessionOptions = FakeSessionOptions
    module.InferenceSession = FakeSession
    module.__version__ = "0.0-fake"
    sys.modules["onnxruntime"] = module


def make_output(rows, transpose: bool = False) -> np.ndarray:
    # YOLOv8: (1, 84, 8400)，前 4 列 cx,cy,w,h，后 80 列类别分数。
    prediction = np.zeros((1, 84, 8400), dtype=np.float32)
    for index, (cx, cy, w, h, score, class_id) in enumerate(rows):
        prediction[0, 0, index] = cx
        prediction[0, 1, index] = cy
        prediction[0, 2, index] = w
        prediction[0, 3, index] = h
        prediction[0, 4 + class_id, index] = score
    return prediction.transpose(0, 2, 1) if transpose else prediction


class DetectorTests(unittest.TestCase):
    def setUp(self) -> None:
        install_fake_onnxruntime()
        self.tmp = temp_dir()
        self.addCleanup(cleanup, self.tmp)
        self.model = self.tmp / "fake.onnx"
        self.model.write_bytes(b"fake")
        self.frame = np.zeros((480, 640, 3), dtype=np.uint8)

    def tearDown(self) -> None:
        sys.modules.pop("onnxruntime", None)

    def test_single_person_maps_back_to_frame(self) -> None:
        FakeSession.output = make_output([(320, 320, 40, 100, 0.9, 0)])
        detector = OnnxYoloDetector(self.model, confidence_threshold=0.35)
        detections = detector.detect(self.frame)
        self.assertEqual(len(detections), 1)
        detection = detections[0]
        self.assertAlmostEqual(detection.x1, 300, delta=2)
        self.assertAlmostEqual(detection.y1, 190, delta=2)
        self.assertAlmostEqual(detection.x2, 340, delta=2)
        self.assertAlmostEqual(detection.y2, 290, delta=2)
        self.assertGreater(detection.confidence, 0.89)

    def test_nms_suppresses_overlapping_boxes(self) -> None:
        FakeSession.output = make_output(
            [
                (320, 320, 40, 100, 0.9, 0),
                (322, 321, 40, 100, 0.8, 0),
                (100, 320, 40, 100, 0.7, 0),
            ]
        )
        detector = OnnxYoloDetector(self.model, nms_iou_threshold=0.45)
        detections = detector.detect(self.frame)
        self.assertEqual(len(detections), 2)

    def test_non_person_class_is_ignored(self) -> None:
        FakeSession.output = make_output(
            [
                (320, 320, 40, 100, 0.9, 0),
                (100, 320, 40, 100, 0.95, 1),
            ]
        )
        detector = OnnxYoloDetector(self.model, person_classes=(0,))
        detections = detector.detect(self.frame)
        self.assertEqual(len(detections), 1)
        self.assertEqual(detections[0].class_id, 0)

    def test_channels_last_output_is_supported(self) -> None:
        FakeSession.output = make_output([(320, 320, 40, 100, 0.9, 0)], transpose=True)
        detector = OnnxYoloDetector(self.model)
        detections = detector.detect(self.frame)
        self.assertEqual(len(detections), 1)

    def test_missing_model_reports_actionable_error(self) -> None:
        with self.assertRaises(DetectorError) as context:
            OnnxYoloDetector(self.tmp / "missing.onnx")
        self.assertIn("模型文件不存在", str(context.exception))


if __name__ == "__main__":
    unittest.main()

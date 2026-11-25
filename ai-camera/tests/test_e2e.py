import csv
import json
import unittest
from pathlib import Path

from ai_camera.api import DeviceAuthError
from ai_camera.detector import MockDetector, scenario_from_counts
from ai_camera.mock_backend import MockAiBackend
from ai_camera.runner import CameraRunner
from ai_camera.settings import load_settings
from ai_camera.video import SyntheticFrameSource
from support import cleanup, temp_dir


class FakeClock:
    def __init__(self) -> None:
        self.value = 0.0

    def clock(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.value += max(0.0, seconds)


class EndToEndTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = temp_dir()
        self.addCleanup(cleanup, self.tmp)

    def test_client_reports_numbers_and_writes_only_numeric_csv(self) -> None:
        server = MockAiBackend(device_id="cam-e2e", device_token="e2e-secret-token", seat_count=96).start()
        self.addCleanup(server.stop)
        settings = load_settings(
            env={
                "AI_CAMERA_BACKEND_URL": server.base_url,
                "AI_CAMERA_DEVICE_ID": "cam-e2e",
                "AI_CAMERA_DEVICE_TOKEN": "e2e-secret-token",
                "AI_CAMERA_DETECTOR": "mock",
                "AI_CAMERA_SOURCE_MODE": "SIMULATED",
                "AI_CAMERA_INFERENCE_INTERVAL_SECONDS": "0.5",
                "AI_CAMERA_REPORT_INTERVAL_SECONDS": "0.5",
                "AI_CAMERA_MIN_HITS_TO_CONFIRM": "1",
                "AI_CAMERA_TRACK_TIMEOUT_SECONDS": "0.4",
                "AI_CAMERA_CSV_LOG": "logs/occupancy.csv",
                "AI_CAMERA_STATE_FILE": "state/camera-state.json",
            },
            cwd=self.tmp,
        )
        clock = FakeClock()
        runner = CameraRunner(
            settings,
            detector=MockDetector(scenario_from_counts([1, 2, 2, 1, 1, 2])),
            source=SyntheticFrameSource(fps=100),
            clock=clock.clock,
            sleeper=clock.sleep,
            max_frames=6,
        )
        exit_code = runner.run()
        self.assertEqual(exit_code, 0)

        self.assertEqual(len(server.records), 6)
        self.assertEqual([record["headCount"] for record in server.records], [1, 2, 2, 1, 1, 2])
        sequences = [record["sequence"] for record in server.records]
        self.assertEqual(sequences, sorted(sequences))
        self.assertEqual(len(sequences), len(set(sequences)))
        for record in server.records:
            self.assertEqual(record["source"], "SIMULATED")
            self.assertTrue(record["collectedAt"].endswith("+08:00"))
            self.assertAlmostEqual(record["occupancyRate"], round(record["headCount"] / 96 * 100, 2), places=2)

        csv_path = Path(self.tmp) / "logs" / "occupancy.csv"
        with csv_path.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.reader(handle))
        self.assertEqual(rows[0], ["collected_at", "head_count", "occupancy_rate"])
        self.assertEqual(len(rows), 7)
        for row in rows[1:]:
            self.assertEqual(len(row), 3)
            self.assertTrue(row[0].endswith("+08:00"))
            self.assertNotIn("cam-e2e", ",".join(row))
            self.assertNotIn("e2e-secret-token", ",".join(row))

        state = json.loads((Path(self.tmp) / "state" / "camera-state.json").read_text(encoding="utf-8"))
        self.assertEqual(set(state), {"lastSequence"})
        log_text = (Path(self.tmp) / "state" / "logs" / "camera.log").read_text(encoding="utf-8")
        self.assertNotIn("e2e-secret-token", log_text)
        self.assertFalse(any(path.suffix.lower() in {".jpg", ".jpeg", ".png", ".mp4"} for path in Path(self.tmp).rglob("*")))

    def test_auth_failure_raises(self) -> None:
        server = MockAiBackend(device_id="cam-e2e", device_token="right-token").start()
        self.addCleanup(server.stop)
        settings = load_settings(
            env={
                "AI_CAMERA_BACKEND_URL": server.base_url,
                "AI_CAMERA_DEVICE_ID": "cam-e2e",
                "AI_CAMERA_DEVICE_TOKEN": "wrong-token",
                "AI_CAMERA_DETECTOR": "mock",
                "AI_CAMERA_CSV_LOG": "logs/occupancy.csv",
                "AI_CAMERA_STATE_FILE": "state/camera-state.json",
            },
            cwd=self.tmp,
        )
        runner = CameraRunner(settings, detector=MockDetector(scenario_from_counts([1])), max_frames=1)
        with self.assertRaises(DeviceAuthError):
            runner.run()


if __name__ == "__main__":
    unittest.main()

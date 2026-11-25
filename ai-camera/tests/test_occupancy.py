import unittest
from datetime import datetime

from ai_camera.occupancy import (
    OccupancySample,
    build_report_payload,
    compute_occupancy_rate,
)
from ai_camera.timeutil import APP_TZ


class OccupancyTests(unittest.TestCase):
    def test_formula_and_rounding(self) -> None:
        self.assertEqual(str(compute_occupancy_rate(42, 96)), "43.75")
        self.assertEqual(str(compute_occupancy_rate(1, 3)), "33.33")
        self.assertEqual(str(compute_occupancy_rate(2, 3)), "66.67")
        self.assertEqual(str(compute_occupancy_rate(0, 96)), "0.00")
        self.assertEqual(str(compute_occupancy_rate(100, 96)), "104.17")

    def test_invalid_values(self) -> None:
        with self.assertRaises(ValueError):
            compute_occupancy_rate(-1, 96)
        with self.assertRaises(ValueError):
            compute_occupancy_rate(1, 0)

    def test_payload_matches_contract(self) -> None:
        sample = OccupancySample.create(42, 96, datetime(2026, 11, 15, 10, 0, 0, tzinfo=APP_TZ))
        payload = build_report_payload(
            sample,
            classroom_id=4,
            device_id="cam-A101-01",
            sequence=1001,
            source="REAL",
        )
        self.assertEqual(
            payload,
            {
                "classroomId": 4,
                "deviceId": "cam-A101-01",
                "headCount": 42,
                "occupancyRate": 43.75,
                "collectedAt": "2026-11-15T10:00:00+08:00",
                "source": "REAL",
                "sequence": 1001,
            },
        )

    def test_invalid_source_and_sequence(self) -> None:
        sample = OccupancySample.create(1, 96, datetime.now(APP_TZ))
        with self.assertRaises(ValueError):
            build_report_payload(sample, classroom_id=1, device_id="d", sequence=1, source="FAKE")
        with self.assertRaises(ValueError):
            build_report_payload(sample, classroom_id=1, device_id="d", sequence=0, source="REAL")


if __name__ == "__main__":
    unittest.main()

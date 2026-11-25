import unittest
from datetime import datetime, timedelta

from ai_camera.api import BackendClient, DeviceAuthError, ValidationError
from ai_camera.mock_backend import MockAiBackend
from ai_camera.timeutil import APP_TZ


def payload(sequence: int, head_count: int = 42, collected_at: datetime | None = None) -> dict:
    collected_at = collected_at or datetime(2026, 11, 15, 10, 0, 0, tzinfo=APP_TZ)
    return {
        "classroomId": 4,
        "deviceId": "cam-test-01",
        "headCount": head_count,
        "occupancyRate": round(head_count / 96 * 100, 2),
        "collectedAt": collected_at.isoformat(timespec="seconds"),
        "source": "REAL",
        "sequence": sequence,
    }


class BackendProtocolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = MockAiBackend(device_id="cam-test-01", device_token="test-token").start()
        self.addCleanup(self.server.stop)
        self.client = BackendClient(self.server.base_url, "cam-test-01", "test-token")

    def test_get_config(self) -> None:
        config = self.client.get_config()
        self.assertEqual(config.classroom_id, 4)
        self.assertEqual(config.seat_count, 96)
        self.assertEqual(config.report_interval_seconds, 30)
        self.assertEqual(config.room_no, "A101")

    def test_report_success(self) -> None:
        response = self.client.report(payload(1001))
        self.assertEqual(response["recordId"], 1)
        self.assertTrue(response["currentUpdated"])
        self.assertEqual(len(self.server.records), 1)

    def test_duplicate_sequence_is_idempotent(self) -> None:
        first = self.client.report(payload(1001))
        second = self.client.report(payload(1001))
        self.assertEqual(first["recordId"], second["recordId"])
        self.assertFalse(second["currentUpdated"])
        self.assertEqual(len(self.server.records), 1)

    def test_rate_mismatch_rejected(self) -> None:
        bad = payload(1001)
        bad["occupancyRate"] = 10.0
        with self.assertRaises(ValidationError) as context:
            self.client.report(bad)
        self.assertEqual(context.exception.error_code, "OCCUPANCY_RATE_MISMATCH")
        self.assertEqual(self.server.records, [])

    def test_wrong_token(self) -> None:
        client = BackendClient(self.server.base_url, "cam-test-01", "wrong")
        with self.assertRaises(DeviceAuthError):
            client.get_config()

    def test_out_of_order_does_not_overwrite_current(self) -> None:
        newer = datetime(2026, 11, 15, 10, 0, 0, tzinfo=APP_TZ)
        older = newer - timedelta(minutes=2)
        self.client.report(payload(1001, 10, newer))
        response = self.client.report(payload(1002, 20, older))
        self.assertFalse(response["currentUpdated"])
        self.assertEqual(self.server.current["headCount"], 10)
        self.assertEqual(len(self.server.records), 2)

    def test_negative_head_count_rejected(self) -> None:
        bad = payload(1001)
        bad["headCount"] = -1
        with self.assertRaises(ValidationError):
            self.client.report(bad)


if __name__ == "__main__":
    unittest.main()

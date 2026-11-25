import threading
import unittest

from ai_camera.api import DeviceAuthError, TransportError, ValidationError
from ai_camera.reporter import ReportDispatcher


def payload(sequence: int) -> dict:
    return {
        "classroomId": 4,
        "deviceId": "cam-test-01",
        "headCount": 10,
        "occupancyRate": 10.42,
        "collectedAt": "2026-11-15T10:00:00+08:00",
        "source": "REAL",
        "sequence": sequence,
    }


class FlakyClient:
    def __init__(self, failures: int = 0) -> None:
        self.failures = failures
        self.attempts: list[dict] = []

    def report(self, body: dict) -> dict:
        self.attempts.append(dict(body))
        if len(self.attempts) <= self.failures:
            raise TransportError("temporary network error")
        return {"recordId": 1, "currentUpdated": True}


class AuthFailClient:
    def report(self, body: dict) -> dict:
        raise DeviceAuthError(401, "设备凭据无效", "DEVICE_UNAUTHORIZED")


class RejectClient:
    def report(self, body: dict) -> dict:
        raise ValidationError(422, "占用率不一致", "OCCUPANCY_RATE_MISMATCH")


class ReporterTests(unittest.TestCase):
    def test_retry_reuses_same_sequence(self) -> None:
        client = FlakyClient(failures=2)
        dispatcher = ReportDispatcher(client, retry_max=5, backoff_seconds=0)
        dispatcher.start()
        dispatcher.submit(payload(1001))
        self.assertTrue(dispatcher.flush(5))
        dispatcher.stop()
        self.assertEqual(dispatcher.sent_count, 1)
        self.assertEqual(dispatcher.attempt_count, 3)
        self.assertEqual([item["sequence"] for item in client.attempts], [1001, 1001, 1001])
        self.assertTrue(all(item["collectedAt"] == "2026-11-15T10:00:00+08:00" for item in client.attempts))

    def test_retry_exhausted_drops(self) -> None:
        client = FlakyClient(failures=99)
        dispatcher = ReportDispatcher(client, retry_max=2, backoff_seconds=0)
        dispatcher.start()
        dispatcher.submit(payload(1001))
        self.assertTrue(dispatcher.flush(5))
        dispatcher.stop()
        self.assertEqual(dispatcher.sent_count, 0)
        self.assertEqual(dispatcher.attempt_count, 2)
        self.assertEqual(dispatcher.dropped_count, 1)

    def test_auth_error_stops_reporting(self) -> None:
        dispatcher = ReportDispatcher(AuthFailClient(), retry_max=3, backoff_seconds=0)
        dispatcher.start()
        dispatcher.submit(payload(1001))
        self.assertTrue(dispatcher.flush(5))
        dispatcher.stop()
        self.assertIsNotNone(dispatcher.fatal_error)
        self.assertEqual(dispatcher.attempt_count, 1)

    def test_validation_error_not_retried(self) -> None:
        dispatcher = ReportDispatcher(RejectClient(), retry_max=3, backoff_seconds=0)
        dispatcher.start()
        dispatcher.submit(payload(1001))
        self.assertTrue(dispatcher.flush(5))
        dispatcher.stop()
        self.assertEqual(dispatcher.attempt_count, 1)
        self.assertEqual(dispatcher.dropped_count, 1)

    def test_queue_is_bounded(self) -> None:
        started = threading.Event()
        release = threading.Event()

        class BlockingClient:
            def report(self, body: dict) -> dict:
                started.set()
                release.wait(2)
                return {"recordId": 1, "currentUpdated": True}

        dispatcher = ReportDispatcher(BlockingClient(), retry_max=1, backoff_seconds=0, queue_limit=2)
        dispatcher.start()
        dispatcher.submit(payload(1))
        self.assertTrue(started.wait(2))
        for sequence in (2, 3, 4):
            dispatcher.submit(payload(sequence))
        self.assertLessEqual(dispatcher.pending_count, 2)
        self.assertGreaterEqual(dispatcher.dropped_count, 1)
        release.set()
        self.assertTrue(dispatcher.flush(5))
        dispatcher.stop()


if __name__ == "__main__":
    unittest.main()

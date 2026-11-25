import json
import unittest
from pathlib import Path

from ai_camera.sequence_store import SequenceStore
from support import cleanup, temp_dir


class SequenceStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = temp_dir()
        self.addCleanup(cleanup, self.tmp)

    def test_monotonic_and_persistent(self) -> None:
        path = self.tmp / "state" / "camera-state.json"
        store = SequenceStore(path, initial_base=1000)
        self.assertEqual(store.next(), 1001)
        self.assertEqual(store.next(), 1002)
        reopened = SequenceStore(path)
        self.assertEqual(reopened.next(), 1003)

    def test_corrupt_state_recovers(self) -> None:
        path = self.tmp / "camera-state.json"
        path.write_text("{not-json", encoding="utf-8")
        store = SequenceStore(path, initial_base=5000)
        self.assertEqual(store.next(), 5001)

    def test_state_file_never_contains_token(self) -> None:
        path = self.tmp / "camera-state.json"
        SequenceStore(path, initial_base=1).next()
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(set(data), {"lastSequence"})


if __name__ == "__main__":
    unittest.main()

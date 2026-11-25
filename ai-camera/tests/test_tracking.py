import unittest

from ai_camera.tracking import Detection, IouCenterTracker


def box(x: float, y: float = 100, w: float = 40, h: float = 100) -> Detection:
    return Detection.from_xywh(x, y, w, h, 0.9)


class TrackerTests(unittest.TestCase):
    def test_confirmation_needs_min_hits(self) -> None:
        tracker = IouCenterTracker(min_hits=2, timeout_seconds=5)
        tracker.update([box(100)], 0.0)
        self.assertEqual(tracker.confirmed_count(0.0), 0)
        tracker.update([box(100)], 1.0)
        self.assertEqual(tracker.confirmed_count(1.0), 1)

    def test_two_people_one_frame(self) -> None:
        tracker = IouCenterTracker(min_hits=1, timeout_seconds=5)
        tracker.update([box(100), box(300)], 0.0)
        self.assertEqual(tracker.confirmed_count(0.0), 2)

    def test_one_track_matches_only_one_detection(self) -> None:
        tracker = IouCenterTracker(min_hits=1, timeout_seconds=5)
        tracker.update([box(100)], 0.0)
        tracker.update([box(100), box(102)], 1.0)
        self.assertEqual(len(tracker.tracks), 2)
        self.assertEqual(len({track.track_id for track in tracker.tracks}), 2)

    def test_missed_frame_within_timeout_keeps_count(self) -> None:
        tracker = IouCenterTracker(min_hits=1, timeout_seconds=5)
        tracker.update([box(100)], 0.0)
        tracker.update([], 1.0)
        self.assertEqual(tracker.confirmed_count(1.0), 1)
        self.assertEqual(tracker.confirmed_count(6.1), 0)

    def test_short_leave_and_return_does_not_double_count(self) -> None:
        tracker = IouCenterTracker(min_hits=1, timeout_seconds=5)
        tracker.update([box(100)], 0.0)
        tracker.update([], 1.0)
        tracker.update([box(100)], 2.0)
        self.assertEqual(tracker.confirmed_count(2.0), 1)
        self.assertEqual(len(tracker.tracks), 1)

    def test_return_after_timeout_creates_new_track(self) -> None:
        tracker = IouCenterTracker(min_hits=1, timeout_seconds=2)
        tracker.update([box(100)], 0.0)
        first_id = tracker.tracks[0].track_id
        tracker.update([box(100)], 3.0)
        self.assertEqual(tracker.confirmed_count(3.0), 1)
        self.assertNotEqual(tracker.tracks[0].track_id, first_id)

    def test_center_distance_association(self) -> None:
        tracker = IouCenterTracker(min_hits=1, timeout_seconds=5, center_distance_ratio=0.5)
        tracker.update([box(100)], 0.0)
        # 先平移 8 像素，仍有 IoU；再平移 16 像素，只能靠中心距离关联。
        tracker.update([box(108)], 1.0)
        tracker.update([box(124)], 2.0)
        self.assertEqual(len(tracker.tracks), 1)
        self.assertEqual(tracker.confirmed_count(2.0), 1)

    def test_too_far_detection_is_new_track(self) -> None:
        tracker = IouCenterTracker(min_hits=1, timeout_seconds=5, center_distance_ratio=0.1)
        tracker.update([box(100)], 0.0)
        tracker.update([box(500)], 1.0)
        self.assertEqual(len(tracker.tracks), 2)


if __name__ == "__main__":
    unittest.main()

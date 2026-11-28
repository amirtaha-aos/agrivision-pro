import unittest

import cv2
import numpy as np

from apple_fruit_tracking import FruitTracker


class FruitTrackerTests(unittest.TestCase):
    def setUp(self):
        self.image = np.random.default_rng(121).integers(45, 210, size=(200, 320, 3), dtype=np.uint8)

    def shifted(self, offset):
        matrix = np.float32([[1, 0, offset], [0, 1, 0]])
        return cv2.warpAffine(self.image, matrix, (320, 200), borderMode=cv2.BORDER_REFLECT_101)

    def boxes(self, offset, positions=(104,)):
        return [dict(box=[(x+offset)/320, .33, (x+offset+15)/320, .43]) for x in positions]

    def test_camera_motion_and_temporary_occlusion_do_not_count_same_fruit_twice(self):
        tracker = FruitTracker()
        first = tracker.update(self.boxes(0), frame=self.shifted(0))[0]
        for offset in (22, 44):
            observed = tracker.update(self.boxes(offset), frame=self.shifted(offset))[0]
            self.assertEqual(observed['id'], first['id'])
        self.assertEqual(tracker.total, 1)
        for offset in range(45, 54):
            tracker.update([], frame=self.shifted(offset))
        for offset in (54, 55, 56):
            recovered = tracker.update(self.boxes(offset), frame=self.shifted(offset))[0]
            self.assertEqual(recovered['id'], first['id'])
        self.assertEqual(tracker.total, 1)

    def test_two_close_fruits_are_counted_separately_and_missing_capture_adds_no_hit(self):
        tracker = FruitTracker()
        first = tracker.update(self.boxes(0, (104, 124)), frame=self.image)
        tracker.skip_frame()
        for step, offset in enumerate((4, 8, 12), 1):
            updated = tracker.update(self.boxes(offset, (124, 104)), frame=self.shifted(offset))
            self.assertEqual([d['id'] for d in updated], [d['id'] for d in first[::-1]])
            self.assertEqual(tracker.total, 2 if step == 3 else 0)

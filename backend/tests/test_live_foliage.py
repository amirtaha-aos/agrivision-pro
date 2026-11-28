import unittest

import cv2
import numpy as np
from live_crop_vision import TrackCounter, inspect_frame


class LiveFoliageTests(unittest.TestCase):
    def test_isolated_crowns_have_independent_colour_and_ids(self):
        frame = np.full((300, 450, 3), (42, 45, 53), np.uint8)
        rng = np.random.default_rng(7)
        for cx in (90, 310):
            region = frame[85:166,cx-40:cx+41]
            yy, xx = np.ogrid[-40:41,-40:41]
            mask = xx**2+yy**2 < 38**2
            region[mask] = (45, 145, 50)
            if cx == 310:
                region[mask & (xx < 1)] = (36, 175, 183)
            noise = rng.integers(-20, 21, (81,81,1))
            region[mask] = np.clip((region + noise)[mask], 0, 255)
        for crop, mode in [('soybean','soy_plants'), ('apple','tree_crowns')]:
            tracks = TrackCounter()
            for _ in range(2):
                data = inspect_frame(frame, crop, 'plant', tracks)
            self.assertEqual((data['mode'], data['total']), (mode, 2))
            self.assertEqual({o['appearance'] for o in data['objects']}, {'mostly_green','inspect_yellow'})

    def test_unresolved_cover_and_empty_frames_are_not_individuals(self):
        for color in [(0, 0, 0), (40, 160, 45)]:
            result = inspect_frame(np.full((160,240,3), color, np.uint8), 'soybean','plant',TrackCounter())
            self.assertEqual(result['objects'], [])

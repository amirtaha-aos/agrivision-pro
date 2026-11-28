import unittest
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np
from apple_fruit_tracking import FruitTracker
from live_crop_stream import render
from live_crop_vision import TrackCounter, apple_surface, inspect_frame, orchard_boxes


class LiveCropTests(unittest.TestCase):
    def test_tile_overlap_counts_one_apple_and_ignores_orange(self):
        tiles = [(np.zeros((100,120,3),np.uint8),0,0),(np.zeros((100,120,3),np.uint8),80,0)]
        def boxes(rows):
            tensor = SimpleNamespace(cpu=lambda:SimpleNamespace(numpy=lambda:np.array(rows)))
            return SimpleNamespace(boxes=SimpleNamespace(data=tensor))
        detections = [boxes([[90,20,110,50,.9,47],[20,20,47,47,.99,49]]),
                      boxes([[10,20,30,50,.8,47],[0,20,11,48,.7,47]])]
        self.assertEqual(orchard_boxes(detections,tiles,200,100),[([90,20,20,30],.9)])

    def test_moving_tracks_are_matched_once_across_reordered_detections_and_short_gap(self):
        tracks = TrackCounter()
        def step(xs):
            return tracks.update([dict(box=[x,.2,x+.06,.3]) for x in xs])
        first = step([.1,.6])
        self.assertEqual(tracks.total,0)
        second = step([.61,.11])
        self.assertEqual([o['id'] for o in second],[first[1]['id'],first[0]['id']])
        self.assertEqual(tracks.total,2)
        for _ in range(2): step([])
        self.assertEqual(step([.15])[0]['id'],first[0]['id'])
        self.assertEqual(tracks.total,2)
        self.assertEqual(TrackCounter().total,0)

    def test_small_and_out_of_focus_fruit_abstain(self):
        self.assertEqual(apple_surface(np.zeros((10,12,3),np.uint8)), 'insufficient_detail')
        self.assertEqual(apple_surface(np.full((60,65,3),(40,50,150),np.uint8)), 'insufficient_detail')

    def test_soy_clusters_and_harvest_do_not_count_apples(self):
        frame = np.full((240,320,3),(20,45,74),np.uint8)
        for center in [(75,70),(190,160)]: cv2.circle(frame,center,18,(49,167,54),-1)
        tracks = TrackCounter()
        for _ in range(2): result = inspect_frame(frame,'soybean','crop',tracks)
        self.assertEqual((result['mode'],result['total']),('soy_regions',2))
        self.assertTrue(all(o['confidence'] is None for o in result['objects']))
        for crop,view in [('soybean','harvest'),('other','crop')]:
            result = inspect_frame(frame,crop,view,TrackCounter())
            self.assertIsNone(result['total'])
            self.assertEqual(result['objects'],[])
            self.assertGreater(result['metrics']['green'],0)

    def test_rejected_frame_never_infers_or_confirms_tracks(self):
        dark = np.zeros((160,240,3), np.uint8)
        sharp = np.random.default_rng(7).integers(45,200,(160,240,3),dtype=np.uint8)
        tracks = TrackCounter()

        with patch('live_crop_vision.apple_detections') as detect:
            detect.side_effect = lambda *_: [dict(box=[.2,.2,.5,.5])]
            original = render(sharp, 'apple', 'crop', tracks, False)
            self.assertEqual(original['total'], 0)
            rejected = render(dark, 'apple', 'crop', tracks, False)
            self.assertTrue(rejected['analysis_skipped'])
            self.assertIn('underexposed', rejected['quality']['issues'])
            self.assertIsNone(rejected['visible'])
            self.assertEqual(rejected['objects'], [])
            self.assertTrue(rejected['image'])
            self.assertEqual(detect.call_count, 1)

            recovered = render(sharp, 'apple', 'crop', tracks, False)
            self.assertFalse(recovered['analysis_skipped'])
            self.assertEqual(recovered['total'], 0)
            self.assertEqual(recovered['objects'][0]['id'], original['objects'][0]['id'])
            self.assertEqual(render(sharp, 'apple', 'crop', tracks, False)['total'], 1)
            for _ in range(6):
                self.assertEqual(render(dark, 'apple', 'crop', tracks, False)['total'], 1)
            for _ in range(2):
                resumed = render(sharp, 'apple', 'crop', tracks, False)
                self.assertEqual(resumed['total'], 1)
                self.assertEqual(resumed['objects'][0]['id'], original['objects'][0]['id'])

    def test_rejected_soybean_frame_never_classifies_disease(self):
        clipped = np.full((160,240,3), 255, np.uint8)
        with patch('field_model.classify_frame') as classify:
            data = render(clipped, 'soybean', 'plant', TrackCounter(), False, True)
        classify.assert_not_called()
        self.assertTrue(data['analysis_skipped'])
        self.assertIn('clipped_highlights', data['quality']['issues'])
        self.assertEqual(data['mode'], 'soy_plants')
        self.assertIsNone(data['research_prediction'])
        self.assertIsNone(data['metrics'])

    def test_selected_orchard_model_uses_existing_live_tracker(self):
        frame = np.random.default_rng(4).integers(45,200,(160,240,3),dtype=np.uint8)
        tracks = TrackCounter()
        with patch('live_crop_vision.orchard_fruit_detections') as orchard, patch('live_crop_vision.apple_detections') as legacy:
            orchard.side_effect = lambda *_, **kwargs: [dict(box=[.2,.2,.5,.5])]
            result = render(frame, 'apple', 'crop', tracks, False, detector='orchard')
            self.assertEqual((result['detector'], result['visible'], result['total']), ('orchard', 1, 0))
            followed = render(frame, 'apple', 'crop', tracks, False, detector='orchard')
            self.assertEqual((followed['visible'], followed['total']), (1, 1))
            legacy.assert_not_called()

    def test_live_v2_dispatches_localization_and_motion_tracker(self):
        frame = np.random.default_rng(8).integers(45,200,(160,240,3),dtype=np.uint8)
        tracker = FruitTracker()
        with patch('live_crop_vision.orchard_fruit_detections') as orchard:
            orchard.side_effect = lambda *_, **kwargs: [dict(box=[.2,.2,.5,.5])]
            for _ in range(3):
                data = render(frame, 'apple', 'crop', tracker, True, detector='orchard-v2')
            self.assertEqual((data['detector'], data['visible'], data['total']), ('orchard-v2', 1, 1))
            self.assertEqual(orchard.call_args.args[1], 2)
            self.assertTrue(orchard.call_args.kwargs['detail'])

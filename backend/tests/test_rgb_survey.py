import asyncio
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import cv2
import numpy as np
from fastapi import HTTPException, UploadFile

from crop_monitoring import MonitoringContext
from monitoring_api import make_monitoring_router
from prepare_rgb_survey import prepare_video


class RGBSurveyTests(unittest.TestCase):
    def setUp(self):
        self.ctx = MonitoringContext(crop='soybean', observed_on='2026-08-01')

    def make_video(self, path, moving=True):
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'MJPG'), 8, (192, 128))
        self.assertTrue(writer.isOpened())
        rng = np.random.default_rng(51)
        base = rng.integers(35, 220, (128, 192, 3), dtype=np.uint8)
        for i in range(12):
            writer.write(np.roll(base, 7*i if moving else 0, axis=1))
        writer.release()

    def test_video_export_keeps_source_resolution_and_provenance_without_fake_scale(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); self.make_video(root/'input.avi')
            result = prepare_video(root/'input.avi', root/'survey', self.ctx, 6)
            self.assertEqual(result['status'], 'prepared_not_reconstructed')
            self.assertGreaterEqual(len(result['accepted_frames']), 3)
            self.assertFalse(result['scale_verified'])
            self.assertFalse(result['coordinates_embedded'])
            self.assertEqual(result['accepted_frames'][-1]['frame_index'], 11)
            self.assertEqual(result['accepted_frames'][-1]['timestamp_seconds'], 11/8)
            for frame in result['accepted_frames']:
                self.assertEqual(cv2.imread(str(root/'survey'/frame['filename'])).shape, (128,192,3))
            self.assertEqual(json.loads((root/'survey/survey_manifest.json').read_text())['status'], result['status'])

    def test_static_clip_is_not_advertised_as_ready_for_reconstruction(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); self.make_video(root/'input.avi', moving=False)
            result = prepare_video(root/'input.avi', root/'survey', self.ctx, 6)
            self.assertEqual(result['status'], 'insufficient_distinct_frames')
            self.assertLess(len(result['accepted_frames']), 3)

    def test_existing_survey_is_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); self.make_video(root/'input.avi')
            (root/'survey').mkdir(); (root/'survey/keep.txt').write_text('keep')
            with self.assertRaises(ValueError): prepare_video(root/'input.avi', root/'survey', self.ctx)
            self.assertEqual((root/'survey/keep.txt').read_text(), 'keep')

    def test_survey_endpoint_archive_and_response_cleanup(self):
        route = {r.path:r.endpoint for r in make_monitoring_router(lambda: None).routes}['/api/monitoring/video-survey']
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'input.avi'; self.make_video(path)
            with path.open('rb') as source:
                response = route(UploadFile(source, filename='input.avi'), self.ctx.model_dump_json(), 6)
            archive = Path(response.path)
            try:
                with zipfile.ZipFile(archive) as z:
                    self.assertIn('survey/survey_manifest.json', z.namelist())
                    self.assertGreaterEqual(len([name for name in z.namelist() if name.endswith('.jpg')]), 3)
            finally:
                asyncio.run(response.background())
            self.assertFalse(archive.exists())

    def test_survey_endpoint_rejects_bad_video_and_bad_limits(self):
        route = {r.path:r.endpoint for r in make_monitoring_router(lambda: None).routes}['/api/monitoring/video-survey']
        for maximum, status in [(2,422), (181,422), (6,400)]:
            with self.assertRaises(HTTPException) as raised:
                route(UploadFile(io.BytesIO(b'bad')), self.ctx.model_dump_json(), maximum)
            self.assertEqual(raised.exception.status_code, status)


if __name__ == '__main__':
    unittest.main()

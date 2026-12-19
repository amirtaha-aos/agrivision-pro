import asyncio
import base64
import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import cv2
import numpy as np
from fastapi import HTTPException, UploadFile

import image_processor
from live_crop_stream import pack_frame, render
from live_crop_vision import TrackCounter
from mission_session_store import MissionSessionStore
from operations_api import _survey_json, plan
from rgb_illumination import capture_quality
from shapely.geometry import LineString
from shapely.ops import unary_union
from survey_operations import SurveyRequest, plan_survey, resume_survey, qgc_plan
from tests.test_survey_operations import gps


class SurveyCacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_parallel_repeats_are_isolated_and_reserve_changes_recalculate(self):
        request = SurveyRequest(boundary=[gps(*p) for p in [(0, 0), (150, 0), (150, 95), (0, 95)]],
                                home=gps(24, 21))
        _survey_json.cache_clear()
        self.addCleanup(_survey_json.cache_clear)
        with patch('operations_api.plan_survey', wraps=plan_survey) as compute:
            first, second = await asyncio.gather(plan(request), plan(request))
            self.assertEqual(compute.call_count, 1)
            self.assertEqual(first, plan_survey(request))
            first['sorties'].clear()
            self.assertTrue(second['sorties'])
            self.assertEqual(second, await plan(request))
            changed = await plan(request.model_copy(update={'reserve_percent': 35.0}))
            self.assertEqual(changed['inputs']['reserve_percent'], 35)
            self.assertEqual(compute.call_count, 2)


class PersistenceTests(unittest.TestCase):
    def test_interrupted_save_preserves_previous_mission(self):
        with TemporaryDirectory() as folder:
            store = MissionSessionStore(Path(folder))
            data = {'mission_data': {'mission_id': 'FARM_SCAN_12'}}
            snapshot = store.save(SimpleNamespace(to_snapshot=lambda: data))
            store.set_active_session_id('FARM_SCAN_12')
            previous = json.loads(json.dumps(snapshot))
            data['mission_data']['unexpected'] = float('nan')
            with self.assertRaises(ValueError):
                store.save(SimpleNamespace(to_snapshot=lambda: data))
            self.assertEqual(store.get_active_session_id(), 'FARM_SCAN_12')
            self.assertEqual(json.loads((Path(folder) / 'FARM_SCAN_12.json').read_text()), previous)
            self.assertEqual(len(list(Path(folder).iterdir())), 2)
            with self.assertRaises(FileNotFoundError):
                store.set_active_session_id('missing')


class VisionRuntimeTests(unittest.TestCase):
    def test_binary_and_json_transport_preserve_image_and_observations(self):
        frame = np.random.default_rng(42).integers(50, 180, (150, 244, 3), dtype=np.uint8)
        args = frame, 'other', 'crop'
        legacy = render(*args, TrackCounter(), False)
        binary = render(*args, TrackCounter(), False, binary=True)
        packet = pack_frame(binary, 1.5)
        offset = 4 + int.from_bytes(packet[:4], 'big')
        self.assertEqual(packet[offset:], base64.b64decode(legacy.pop('image')))
        self.assertEqual(json.loads(packet[4:offset]), dict(legacy, type='frame', seconds=1.5))
        self.assertLess(len(packet), len(json.dumps(binary, default=lambda v: base64.b64encode(v).decode())))

    def test_quality_matches_float64_reference_at_light_limits(self):
        frame = np.random.default_rng(57).integers(0, 256, (129, 210, 3), dtype=np.uint8)
        frame[:28, :] = 246
        frame[28:42, :] = 245
        quality = capture_quality(frame, gain=1)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        self.assertEqual(quality['sharpness'], round(float(cv2.Laplacian(gray, cv2.CV_64F).var()), 2))
        self.assertEqual(quality['clipped_fraction'], round(float(np.mean(frame.min(axis=2) > 245)), 4))
        self.assertEqual(quality['dark_fraction'], round(float(np.mean(frame.max(axis=2) < 30)), 4))

    def test_camera_preview_shared_but_snapshot_always_fresh_and_stop_invalidates(self):
        device = image_processor.ImageProcessor()
        device.processing = True
        device.static_frame = np.zeros((32, 32, 3), dtype=np.uint8)
        with patch.object(device, 'process_frame', side_effect=lambda frame, mode: (frame, {'mode': mode})) as run:
            with patch('image_processor.time.monotonic', return_value=10):
                a, b = device.preview(), device.preview()
                self.assertEqual(a[2], b[2])
                self.assertEqual(run.call_count, 1)
                device.capture_snapshot()
                self.assertEqual(run.call_count, 2)
                device.set_mode('cv')
                self.assertEqual(device.preview()[1]['mode'], 'cv')
                self.assertEqual(run.call_count, 3)
                device.stop_camera()
                self.assertEqual(device.get_frame(), (None, None))

    def test_camera_status_and_failure_do_not_echo_stream_locations(self):
        device = image_processor.ImageProcessor()
        with patch.object(image_processor, 'processor', device):
            device.camera_source = 'rtsp://camera.invalid/stream'
            self.assertIsNone(device.get_camera_status()['source'])
            device.camera_source = 0
            self.assertEqual(device.get_camera_status()['source'], 0)
            camera = image_processor.CameraInput(source='rtsp://camera.invalid/stream')
            with patch.object(device, 'start_camera', side_effect=RuntimeError(camera.source)) as start:
                with self.assertRaises(HTTPException) as error:
                    image_processor.start_camera(camera=camera)
                start.assert_called_once_with(camera.source)
                self.assertEqual(error.exception.status_code, 400)
                self.assertNotIn(camera.source, error.exception.detail)

    def test_delayed_camera_processing_does_not_restore_stopped_camera(self):
        device = image_processor.ImageProcessor()
        device.processing = True
        device.static_frame = np.zeros((32, 32, 3), dtype=np.uint8)
        def stop(frame, mode):
            device.stop_camera()
            return frame, {}
        with patch.object(device, 'process_frame', side_effect=stop):
            self.assertEqual(device.get_frame(), (None, None))
            self.assertIsNone(device.last_frame_timestamp)

    def test_upload_decodes_selected_frames_and_releases_capture_on_error(self):
        capture = MagicMock()
        capture.get.side_effect = lambda prop: {cv2.CAP_PROP_FPS: 10, cv2.CAP_PROP_FRAME_COUNT: 20}.get(prop, 100)
        capture.retrieve.return_value = (True, np.zeros((64, 64, 3), np.uint8))
        def analyze():
            return image_processor.analyze_uploaded_video(
                UploadFile(BytesIO(b'unit test'), filename='video.mp4'), 'cv', 5, 3, 'apple', 'off')
        with patch('image_processor.cv2.VideoCapture', return_value=capture), patch.object(
            image_processor.processor, 'process_frame', side_effect=lambda frame, mode: (frame, {})
        ):
            summary = analyze()
            self.assertEqual([row['frame_index'] for row in summary['frames']], [0, 5, 10])
            self.assertEqual(capture.grab.call_count, 11)
            self.assertEqual(capture.retrieve.call_count, 3)
            capture.get.side_effect = lambda prop: float('nan')
            with self.assertRaises(HTTPException) as error:
                analyze()
            self.assertEqual(error.exception.status_code, 400)
            self.assertEqual(capture.release.call_count, 2)


class PublishedFieldTests(unittest.TestCase):
    def test_return_and_resume_keep_exact_remaining_scan_geometry(self):
        catalog = Path(__file__).resolve().parents[2] / 'dashboard/public/real-field-surveys.json'
        fields = json.loads(catalog.read_text())['fields']
        self.assertGreaterEqual(len(fields), 4)

        def lines(plan):
            return [LineString([(a['x'], a['y']), (b['x'], b['y'])])
                    for sortie in plan['sorties']
                    for a, b in zip(sortie['points'], sortie['points'][1:])
                    if a['action'] == 'scan_start' and b['action'] == 'scan_end']

        for parcel in fields:
            with self.subTest(parcel=parcel['id']):
                request = SurveyRequest.model_validate(parcel['request'])
                original = plan_survey(request)
                resumed = resume_survey(original, 1, 1)
                expected, actual = lines(original)[1:], lines(resumed)
                # Replanning may split an unfinished pass at a different battery break.
                self.assertEqual(expected[0].coords[0], actual[0].coords[0])
                self.assertAlmostEqual(sum(s.length for s in expected), sum(s.length for s in actual))
                for a, b in ((actual, expected), (expected, actual)):
                    self.assertLess(unary_union(a).difference(unary_union(b).buffer(.001)).length, .001)
                for survey in (original, resumed):
                    for sortie in survey['sorties']:
                        end = sortie['points'][-1]
                        self.assertEqual((end['x'], end['y']), (0, 0))
                        self.assertGreaterEqual(sortie['battery_on_landing_percent'], request.reserve_percent - .05)
                        items = qgc_plan(survey, sortie['number'])['mission']['items']
                        self.assertEqual((items[0]['command'], items[-1]['command']), (22, 21))

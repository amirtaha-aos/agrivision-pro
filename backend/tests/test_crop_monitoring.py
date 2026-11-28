import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from datetime import date, datetime, timezone

import cv2
import numpy as np
from fastapi import HTTPException, UploadFile
from pydantic import ValidationError

from crop_monitoring import MonitoringContext, analyze_frame, monitoring_plan, report, summarize_frames, yield_scenarios
from monitoring_api import make_monitoring_router
from evaluate_monitoring import evaluate
from pathlib import Path
from reconstruct_field import prepare
from solar_geometry import solar_position


def context(**kwargs):
    return MonitoringContext(crop='apple', observed_on=date(2026, 8, 1), **kwargs)

def textured_frame():
    rng = np.random.default_rng(42)
    return rng.integers(45, 210, (128, 192, 3), dtype=np.uint8)

class CropMonitoringTests(unittest.TestCase):
    def test_rejects_crop_stage_mismatch_and_unknown_keys(self):
        for kwargs in [dict(stage='R6'), dict(crop_type='apple'), dict(roi=[0, 0, float('nan'), 1])]:
            with self.assertRaises(ValidationError): context(**kwargs)

    def test_roi_and_dates_are_validated(self):
        for roi in [[0,0,2,1], [.7,0,.2,1], [0,0,1]]:
            with self.assertRaises(ValidationError): context(roi=roi)
        with self.assertRaises(ValidationError): context(expected_harvest=date(2026,7,1))

    def test_calendar_uses_observation_not_machine_time(self):
        plan = monitoring_plan(context(stage='preharvest', expected_harvest=date(2026,9,10)))
        self.assertEqual(plan['next_observation'], '2026-08-08')
        self.assertEqual(plan['apple_maturity_sampling_start'], '2026-08-06')

    def test_unknown_stage_never_guessed(self):
        self.assertEqual(monitoring_plan(context())['stage_source'], 'unknown')
        self.assertIsNone(monitoring_plan(context())['current'])

    def test_black_white_and_blur_rejected(self):
        for frame in [np.zeros((128,128,3), np.uint8), np.full((128,128,3),255,np.uint8),
                      cv2.GaussianBlur(textured_frame(),(41,41),0)]:
            result, _ = analyze_frame(frame, context())
            self.assertFalse(result['usable'])
            self.assertIsNone(result['metrics'])

    def test_exposure_correction_keeps_black_frame_unusable(self):
        result, _ = analyze_frame(np.zeros((128, 128, 3), np.uint8),context())
        self.assertEqual(result['quality']['exposure_gain'], 1)
        self.assertEqual(result['quality']['light_support_pct'], 0)
        self.assertFalse(result['usable'])

    def test_clipping_in_one_colour_channel_rejects_colour_measurement(self):
        frame = textured_frame()
        frame[:, :, 1] = 255
        result, _ = analyze_frame(frame, context())
        self.assertIn('clipped_highlights', result['quality']['issues'])
        self.assertIsNone(result['metrics'])

    def test_solar_geometry_matches_instant_across_offsets(self):
        noon = datetime.fromisoformat('2026-08-15T12:00:00-04:00')
        site = (48.77685, -64.43374)
        sun = solar_position(noon, *site)
        self.assertEqual(sun, solar_position(noon.astimezone(timezone.utc), *site))
        morning = solar_position(noon.replace(hour=7), *site)
        self.assertGreater(sun['elevation_deg'], morning['elevation_deg'] + 25)
        self.assertGreater(sun['azimuth_deg'], morning['azimuth_deg'])
        with self.assertRaises(ValueError):
            solar_position(noon.replace(tzinfo=None), *site)

    def test_no_fabricated_diagnosis_or_accuracy(self):
        result, _ = analyze_frame(textured_frame(), context())
        self.assertTrue(result['usable'])
        for key in ['object_count','disease','maturity','model_accuracy']:
            self.assertIsNone(result[key])
        for key in ['green_pixel_pct','yellow_pixel_pct','valid_colour_pct']:
            self.assertTrue(0 <= result['metrics'][key] <= 100)
        json.dumps(result, allow_nan=False)

    def test_soybean_maturity_not_diagnosed_as_disease(self):
        ctx = MonitoringContext(crop='soybean', stage='R7_R8', observed_on='2026-09-01')
        result, _ = analyze_frame(textured_frame(),ctx)
        self.assertIn('senescence',result['interpretation'])
        self.assertIsNone(result['disease'])

    def test_tiny_roi_rejected(self):
        with self.assertRaises(ValueError):
            analyze_frame(textured_frame(),context(roi=[0,0,.01,.01]))

    def test_repeated_frames_not_summed(self):
        frame, _ = analyze_frame(textured_frame(),context())
        summary = summarize_frames([frame]*20)
        self.assertIsNone(summary['unique_object_count'])
        self.assertEqual(summary['rgb_metrics']['green_pixel_pct']['median'],frame['metrics']['green_pixel_pct'])

    def test_no_yield_without_field_measurements(self):
        self.assertEqual(yield_scenarios(context(stage='preharvest'))['status'],'insufficient_evidence')

    def apple_sample(self):
        return dict(zone='A',density_per_ha=1000,sampled_units=10,organs_count=1000,
                    mature_mass_g_low=150,mature_mass_g_high=200)

    def test_apple_units_and_zero_counts(self):
        sample = self.apple_sample()
        result=yield_scenarios(context(stage='fruit_growth',yield_samples=[sample]))
        self.assertEqual(result['zones'][0]['low_kg_per_ha'],15000)
        self.assertEqual(result['zones'][0]['high_kg_per_ha'],20000)
        sample['organs_count']=0
        self.assertEqual(yield_scenarios(context(stage='preharvest',yield_samples=[sample]))['zones'][0]['high_kg_per_ha'],0)

    def test_soybean_units(self):
        ctx=MonitoringContext(crop='soybean',stage='R6',observed_on='2026-08-01',yield_samples=[
            dict(zone='A',density_per_ha=300000,sampled_units=10,organs_count=300,
                 seeds_per_pod=2.5,mature_mass_g_low=.15,mature_mass_g_high=.2)])
        result=yield_scenarios(ctx)
        self.assertEqual(result['zones'][0]['low_kg_per_ha'],3375)
        self.assertEqual(result['zones'][0]['high_kg_per_ha'],4500)
        self.assertIsNone(result['kg_per_ha'])

    def test_early_growth_abstains_even_with_measurements(self):
        self.assertEqual(yield_scenarios(context(stage='bloom',yield_samples=[self.apple_sample()]))['status'],'insufficient_evidence')

    def test_invalid_samples_and_duplicates_rejected(self):
        for update in [dict(density_per_ha=float('inf')),dict(sampled_units=0),dict(mature_mass_g_high=100),dict(retention_low=.8,retention_high=.5)]:
            with self.assertRaises(ValidationError): context(yield_samples=[dict(self.apple_sample(),**update)])
        with self.assertRaises(ValidationError): context(yield_samples=[self.apple_sample()]*2)

    def test_spatial_points_are_camera_positions_with_provenance(self):
        ctx=context(mission_id='M1',drone_id='D2',frame_locations=[dict(frame_index=0,capture_id='c1',
            captured_at='2026-08-01T12:00:00-04:00',latitude=43,longitude=-80,altitude_wgs84_m=320,horizontal_accuracy_m=.1)])
        frame,_=analyze_frame(textured_frame(),ctx)
        payload=report(ctx,[dict(frame,frame_index=0)],{})
        feature=payload['spatial']['features'][0]
        self.assertEqual(feature['geometry']['coordinates'],[-80,43,320])
        self.assertGreater(feature['properties']['solar_position']['elevation_deg'], 40)
        self.assertEqual(payload['illumination']['solar_frames'], 1)
        self.assertIsNone(report(context(),[frame],{})['illumination']['elevation_range_deg'])
        self.assertEqual(feature['id'],'M1:D2:c1')
        self.assertEqual(payload['reconstruction']['status'],'not_reconstructed')
        self.assertEqual(len(report(context(),[frame],{})['spatial']['features']),0)


class MonitoringAPITests(unittest.TestCase):
    def setUp(self):
        router=make_monitoring_router(lambda: None)
        self.routes={r.path:r.endpoint for r in router.routes}
        self.meta=context(stage='preharvest').model_dump_json()

    def test_live_without_camera_is_conflict(self):
        with self.assertRaises(HTTPException) as cm: self.routes['/api/monitoring/live'](context())
        self.assertEqual(cm.exception.status_code,409)

    def test_invalid_image_and_context_are_client_errors(self):
        with self.assertRaises(HTTPException) as cm:
            self.routes['/api/monitoring/image'](UploadFile(io.BytesIO(b'not-image')),self.meta)
        self.assertEqual(cm.exception.status_code,400)
        with self.assertRaises(HTTPException) as cm:
            self.routes['/api/monitoring/image'](UploadFile(io.BytesIO(b'not-image')),'{}')
        self.assertEqual(cm.exception.status_code,422)

    def test_image_route_returns_preview_and_no_yield(self):
        _,encoded=cv2.imencode('.jpg',textured_frame())
        result=self.routes['/api/monitoring/image'](UploadFile(io.BytesIO(encoded.tobytes())),self.meta)
        self.assertTrue(result['preview'])
        self.assertEqual(result['yield_estimate']['status'],'insufficient_evidence')

    def test_video_samples_whole_clip_and_releases_resources(self):
        with tempfile.TemporaryDirectory() as folder:
            path=os.path.join(folder,'test.avi')
            writer=cv2.VideoWriter(path,cv2.VideoWriter_fourcc(*'MJPG'),10,(192,128))
            self.assertTrue(writer.isOpened())
            for _ in range(30): writer.write(textured_frame())
            writer.release()
            with open(path,'rb') as handle:
                result=self.routes['/api/monitoring/video'](UploadFile(handle,filename='test.avi'),self.meta,6)
        self.assertEqual(result['source']['requested_indices'],[0,5,11,17,23,29])
        self.assertEqual(result['source']['failed_indices'],[])
        self.assertEqual(result['frames'][-1]['timestamp_seconds'],2.9)
        self.assertEqual(result['previews'][-1]['frame_index'],29)
        self.assertIsNone(result['summary']['unique_object_count'])
        json.dumps(result,allow_nan=False)

    def test_bad_video_and_frame_limit(self):
        for limit,code in [(0,422),(181,422),(3,400)]:
            with self.assertRaises(HTTPException) as cm:
                self.routes['/api/monitoring/video'](UploadFile(io.BytesIO(b'bad')),self.meta,limit)
            self.assertEqual(cm.exception.status_code,code)

    def test_wrong_seek_position_is_not_given_requested_frame_geolocation(self):
        capture = MagicMock()
        capture.isOpened.return_value = True
        capture.set.return_value = True
        capture.read.side_effect = lambda: (True, textured_frame())
        capture.get.side_effect = lambda prop: {cv2.CAP_PROP_FPS:10, cv2.CAP_PROP_FRAME_COUNT:30,
            cv2.CAP_PROP_FRAME_WIDTH:192, cv2.CAP_PROP_FRAME_HEIGHT:128,
            cv2.CAP_PROP_POS_FRAMES:100}.get(prop,0)
        with patch('monitoring_api.cv2.VideoCapture',return_value=capture):
            with self.assertRaises(HTTPException) as cm:
                self.routes['/api/monitoring/video'](UploadFile(io.BytesIO(b'video')),self.meta,3)
        self.assertEqual(cm.exception.status_code,400)
        capture.release.assert_called_once()

class EvaluationTests(unittest.TestCase):
    def test_errors_include_abstention_coverage(self):
        result=evaluate(dict(quantity='yield_kg_ha',training_groups=['train'],records=[
            dict(group='test-2026',crop='soybean',actual=100,predicted=90),
            dict(group='test-2026',crop='soybean',actual=0,predicted=10),
            dict(group='test-2027',crop='soybean',actual=80,predicted=None)]))['by_crop']['soybean']
        self.assertEqual(result['mae'],10)
        self.assertEqual(result['rmse'],10)
        self.assertEqual(result['bias'],0)
        self.assertAlmostEqual(result['coverage'],2/3)

    def test_training_overlap_rejected(self):
        with self.assertRaises(ValueError):
            evaluate(dict(quantity='object_count',training_groups=['same'],records=[
                dict(group='same',crop='apple',actual=1,predicted=1)]))

class ReconstructionBridgeTests(unittest.TestCase):
    def test_missing_photos_fail_without_running_docker(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError): prepare(folder,'opendronemap/odm:test')

    def test_dry_run_and_preservation(self):
        with tempfile.TemporaryDirectory() as folder:
            images=Path(folder)/'images';images.mkdir()
            for i in range(3):
                cv2.imwrite(str(images/f'{i}.jpg'),np.roll(textured_frame(),i,axis=1))
            plan=prepare(folder,'opendronemap/odm:test')
            self.assertEqual(plan['status'],'prepared_not_reconstructed')
            self.assertIn('--pull=never',plan['command'])
            self.assertIn('--3d-tiles',plan['command'])
            (Path(folder)/'opensfm').mkdir()
            with self.assertRaises(ValueError): prepare(folder,'opendronemap/odm:test')

if __name__ == '__main__':
    unittest.main()

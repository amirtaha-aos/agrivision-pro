import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from starlette.requests import Request

from crop_monitoring import MonitoringContext, monitoring_plan
from monitoring_api import make_monitoring_router
from real_video_samples import byte_range, make_sample_router


class RealVideoSamplesTests(unittest.TestCase):
    def test_undated_footage_does_not_invent_a_monitoring_date(self):
        ctx=MonitoringContext(crop='apple',observed_on=None)
        result=monitoring_plan(ctx)
        self.assertIsNone(result['next_observation'])
        self.assertEqual(result['date_status'],'unknown_no_calendar_schedule')

    def test_ranges_include_suffix_and_reject_bad_offsets(self):
        self.assertEqual(byte_range('bytes=0-99',1000),(0,99))
        self.assertEqual(byte_range('bytes=900-',1000),(900,999))
        self.assertEqual(byte_range('bytes=-20',1000),(980,999))
        self.assertEqual(byte_range('bytes=900-2000',1000),(900,999))
        for value in ('bytes=1000-', 'bytes=6-3', 'bytes=-0', 'bytes=-', 'bytes=0-4,8-9', 'items=0-1'):
            with self.assertRaises(HTTPException) as cm: byte_range(value,1000)
            self.assertEqual(cm.exception.status_code,416)

    def test_router_prefix_is_not_duplicated(self):
        paths={r.path for r in make_monitoring_router(lambda:None).routes}
        self.assertIn('/api/monitoring/samples',paths)
        self.assertIn('/api/monitoring/samples/{sample_id}/analyze',paths)

    def test_media_range_headers_and_allowlist(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); (root/'clip.mp4').write_bytes(b'0123456789')
            (root/'manifest.json').write_text(json.dumps([{'id':'test-clip','filename':'clip.mp4'}]))
            route={r.path:r.endpoint for r in make_sample_router(None).routes}['/samples/{sample_id}/video']
            with patch('real_video_samples.ROOT',root):
                request=Request({'type':'http','method':'HEAD','headers':[(b'range',b'bytes=2-5')]})
                response=route('test-clip',request)
                self.assertEqual(response.status_code,206)
                self.assertEqual(response.headers['content-range'],'bytes 2-5/10')
                self.assertEqual(response.headers['content-length'],'4')
                for sample_id in ('missing','../clip','test-clip/../../secret'):
                    with self.assertRaises(HTTPException) as cm: route(sample_id,request)
                    self.assertEqual(cm.exception.status_code,404)

    def test_catalog_is_empty_without_local_assets(self):
        with tempfile.TemporaryDirectory() as folder, patch('real_video_samples.ROOT',Path(folder)):
            route={r.path:r.endpoint for r in make_sample_router(None).routes}['/samples']
            self.assertEqual(route()['samples'],[])


if __name__=='__main__': unittest.main()

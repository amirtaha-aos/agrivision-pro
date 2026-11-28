import json
from io import BytesIO
from unittest import IsolatedAsyncioTestCase
from zipfile import ZipFile

from fastapi import FastAPI

from operations_api import router
from survey_geometry import _local_to_latlon
from survey_operations import qgc_plan, trajectory_csv


def point(x, y):
    lat, lon = _local_to_latlon(x, y, 45, -75)
    return {'lat': lat, 'lon': lon}


def scan_segments(plan):
    return [
        (a['x'], a['y'], b['x'], b['y'])
        for sortie in plan['sorties']
        for a, b in zip(sortie['points'], sortie['points'][1:])
        if a['action'] == 'scan_start' and b['action'] == 'scan_end'
    ]


class OperationsResumeTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = FastAPI()
        self.app.include_router(router)
        self.survey = {
            'boundary': [
                point(0, 0), point(130, 0), point(130, 40),
                point(55, 40), point(55, 140), point(0, 140),
            ],
            'home': point(28, 27),
        }
        status, _, body = await self.post('/api/operations/plan', self.survey)
        self.assertEqual(status, 200, body)
        self.original = json.loads(body)
        self.checkpoint = {'survey': self.survey, 'sortie_number': 1, 'completed_sections': 1}
        self.resume = '/api/operations/resume'

    async def post(self, url, payload):
        # Invoke the HTTP routes through ASGI without an installed HTTP client or socket.
        path, _, query = url.partition('?')
        response = []

        async def receive():
            return {'type': 'http.request', 'body': json.dumps(payload).encode(), 'more_body': False}

        async def send(message):
            response.append(message)

        await self.app({
            'type': 'http', 'method': 'POST', 'path': path,
            'query_string': query.encode(),
            'headers': [(b'content-type', b'application/json')],
            'server': ('testserver', 80), 'scheme': 'http',
        }, receive, send)
        return (response[0]['status'], dict(response[0]['headers']),
                b''.join(part['body'] for part in response[1:]))

    async def test_checkpoint_rebuilds_pending_plan_and_exports_it(self):
        status, _, body = await self.post(self.resume, self.checkpoint)
        self.assertEqual(status, 200, body)
        pending = json.loads(body)
        original_segments = scan_segments(self.original)
        self.assertGreater(len(original_segments), 1)
        self.assertEqual(scan_segments(pending), original_segments[1:])
        self.assertEqual(pending['home'], self.original['home'])
        self.assertEqual(pending['boundary'], self.original['boundary'])

        status, headers, body = await self.post(f'{self.resume}/export/1', self.checkpoint)
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body), qgc_plan(pending, 1))
        self.assertEqual(headers[b'content-disposition'], b'attachment; filename="resume-sortie-1.plan"')
        status, headers, body = await self.post('/api/operations/export/1', self.survey)
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body), qgc_plan(self.original, 1))
        self.assertEqual(headers[b'content-disposition'], b'attachment; filename="sortie-1.plan"')

        status, _, body = await self.post(f'{self.resume}/export/1?format=csv', self.checkpoint)
        self.assertEqual(status, 200)
        self.assertEqual(body.decode(), trajectory_csv(pending, 1))
        status, _, body = await self.post(f'{self.resume}/export/1?format=zip', self.checkpoint)
        self.assertEqual(status, 200)
        with ZipFile(BytesIO(body)) as archive:
            self.assertIn(b'Time_msec,x_m,y_m,z_m', archive.read('survey-drone.csv'))

    async def test_invalid_checkpoint_is_rejected_for_preview_and_export(self):
        for changes in (
            {'sortie_number': 0},
            {'sortie_number': len(self.original['sorties']) + 1},
            {'completed_sections': -1},
            {'completed_sections': True},
            {'completed_sections': 1.0},
            {'completed_sections': '1'},
            {'completed_sections': len(scan_segments(self.original)) + 1},
            {'sorties': []},
        ):
            for endpoint in (self.resume, f'{self.resume}/export/1'):
                with self.subTest(endpoint=endpoint, changes=changes):
                    status, _, _ = await self.post(endpoint, {**self.checkpoint, **changes})
                    self.assertEqual(status, 422)

    async def test_completed_survey_has_no_resume_exports(self):
        last_sortie = self.original['sorties'][-1]
        completed = len(scan_segments({'sorties': [last_sortie]}))
        checkpoint = {
            **self.checkpoint, 'sortie_number': last_sortie['number'],
            'completed_sections': completed,
        }
        status, _, body = await self.post(self.resume, checkpoint)
        self.assertEqual(status, 200, body)
        result = json.loads(body)
        self.assertEqual(result['sorties'], [])
        self.assertEqual(result['total_minutes'], 0)
        status, _, _ = await self.post(f'{self.resume}/export/1', checkpoint)
        self.assertEqual(status, 422)

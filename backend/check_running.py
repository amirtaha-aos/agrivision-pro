"""Check a running local AgriVision stack without connecting or commanding hardware."""
import argparse
import asyncio
import json
from urllib.request import build_opener, ProxyHandler, Request

import cv2
import numpy as np
import websockets

local = build_opener(ProxyHandler({}))


def read(url, data=None):
    request = Request(url, data=None if data is None else json.dumps(data).encode(),
                      headers={'Content-Type': 'application/json'})
    with local.open(request, timeout=60) as response:
        return response.read()


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


async def streams(dashboard, flight, image, model):
    async with websockets.connect(flight + '/ws/telemetry', origin=dashboard) as socket:
        packet = json.loads(await asyncio.wait_for(socket.recv(), 6))
        require(isinstance(packet.get('connected'), bool), 'Missing telemetry link status')
        if not packet['connected']:
            require(packet.get('battery_percentage') is None, 'Unexpected offline battery')
        print('Telemetry stream OK. Controller connected:', packet['connected'])

    async with websockets.connect(image + '/ws/crop-live', origin=dashboard) as socket:
        await socket.send(json.dumps(dict(source='sample', sample='soybean-seedling-plot',
                                          view='seedling', detector=model, transport='jpeg-v1')))
        ready = json.loads(await asyncio.wait_for(socket.recv(), 20))
        require(ready.get('type') == 'ready', ready.get('message', 'Could not open plot'))
        await socket.send('next')
        packet = await asyncio.wait_for(socket.recv(), 60)
        require(isinstance(packet, bytes), 'Missing JPEG frame. Check image processor logs.')
        offset = 4 + int.from_bytes(packet[:4], 'big')
        meta = json.loads(packet[4:offset])
        frame = cv2.imdecode(np.frombuffer(packet[offset:], np.uint8), cv2.IMREAD_COLOR)
        require(frame is not None and frame.shape[:2] == (meta['height'], meta['width']),
                'JPEG dimensions disagree with metadata')
        require(meta['mode'] == 'soy_seedlings' and meta['detector'] == model
                and meta.get('visible') == len(meta['objects']) and meta['reference_visible'] > 0,
                'Invalid plot measurements')
        print(f"Live image OK. {model}, {meta['visible']} candidates, {meta['reference_visible']} labels")


def check(offset):
    dashboard = f'http://127.0.0.1:{3000 + offset}'
    flight = f'127.0.0.1:{8000 + offset}'
    image = f'127.0.0.1:{8001 + offset}'
    require(b'AgriVision Pro' in read(dashboard), 'Unexpected dashboard')
    catalog = json.loads(read(f'http://{image}/api/monitoring/samples'))
    model = 'soy-seedlings' if catalog['installed_detectors']['soy-seedlings'] else 'legacy'
    if model == 'legacy':
        print('Optional seedling weights absent. Checking the foliage pipeline only.')
    asyncio.run(streams(dashboard, 'ws://' + flight, 'ws://' + image, model))

    operations = f'http://{flight}/api/operations/'
    fields = json.loads(read(dashboard + '/real-field-surveys.json'))['fields']
    require(fields, 'Missing field boundaries')
    for field in fields:
        inputs = field['request']
        plan = json.loads(read(operations + 'plan', inputs))
        require(plan['sorties'] and all(s['points'][-1]['action'] == 'return'
                and s['battery_on_landing_percent'] >= inputs['reserve_percent'] - .05
                for s in plan['sorties']), 'Unexpected return point or reserve')
        items = json.loads(read(operations + 'export/1?format=plan', inputs))['mission']['items']
        require(items[0]['command'] == 22 and items[-1]['command'] == 21, 'Invalid QGC endpoints')
        require(len(read(operations + 'export/1?format=csv', inputs).splitlines()) > 2, 'Empty CSV')
        resumed = json.loads(read(operations + 'resume', dict(survey=inputs, sortie_number=1,
                                                              completed_sections=1)))
        require(resumed['sorties'], 'Missing remaining route')
        print(f"{field['name']} OK. {len(plan['sorties'])} sorties, "
              f"{plan['estimated_image_coverage_percent']}% modeled coverage")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port-offset', type=int, default=0, help='Same offset as start.py')
    args = parser.parse_args()
    if not 0 <= args.port_offset <= 65535 - 8001:
        parser.error('Invalid local port offset')
    check(args.port_offset)

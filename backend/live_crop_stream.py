import asyncio
import base64
import hashlib
import json
import math
import struct
import time
from io import BytesIO
from urllib.parse import urlparse

import cv2
import numpy as np
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from PIL import Image, UnidentifiedImageError
from websockets.exceptions import ConnectionClosed

from apple_fruit_tracking import FRUIT_CONFIRMATION_HITS, FruitTracker
from live_crop_vision import TrackCounter, inspect_frame
from real_video_samples import asset, sample_by_id
from rgb_illumination import capture_quality


class SamplePlayback:
    def __init__(self, item):
        media = asset(item, 'filename')
        self.still = item.get('kind') == 'image'
        self.picture = None
        self.cap = None
        self.reference = None
        self.reference_seen = set()
        self.index = 0
        reference_key = 'plant_reference' if item.get('plant_reference') else 'fruit_reference'
        if item.get(reference_key):
            with media.open('rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            reference = json.loads(asset(item, reference_key).read_text())
            if reference.get('media_sha256', reference.get('video_sha256')) != digest:
                raise ValueError('Reference does not match this sample')
            self.reference = reference['frames']
        if self.still:
            self.picture = cv2.imread(str(media))
            if self.picture is None:
                raise ValueError('Could not open the selected image')
            fps = frames = 1
        else:
            self.cap = cv2.VideoCapture(str(media))
            fps = self.cap.get(cv2.CAP_PROP_FPS)
            if not self.cap.isOpened() or not math.isfinite(fps) or fps <= 0:
                self.close()
                raise ValueError('Could not open the selected recording')
            frames = self.cap.get(cv2.CAP_PROP_FRAME_COUNT)
        if self.reference is not None and len(self.reference) != frames:
            self.close()
            raise ValueError('Reference and sample have different frame counts')
        self.fps = fps
        self.step = max(1, round(fps / 6))

    def close(self):
        if self.cap is not None:
            self.cap.release()

    def read(self):
        if self.still:
            if self.index:
                return None, None, None
            frame = self.picture
        else:
            if self.index:
                for _ in range(self.step-1):
                    if not self.cap.grab():
                        return None, None, None
            ok, frame = self.cap.read()
            if not ok:
                return None, None, None
        timestamp = self.index / self.fps
        reference = {}
        if self.reference is not None:
            annotation = self.reference[self.index]
            reference['reference_visible'] = annotation.get('visible_plants', annotation.get('visible_fruit'))
            if 'source_apple_ids' in annotation:
                self.reference_seen.update(annotation['source_apple_ids'])
                reference['reference_unique'] = len(self.reference_seen)
            if 'boxes' in annotation:
                reference['reference_boxes'] = annotation['boxes']
        self.index += self.step
        return frame, timestamp, reference


def decode_jpeg(data):
    if not data or len(data)>2*1024**2:
        raise ValueError('Frame exceeds the 2 MiB JPEG limit')
    try:
        with Image.open(BytesIO(data)) as header:
            if header.format != 'JPEG' or min(header.size)<32 or max(header.size)>1920:
                raise ValueError('Send JPEG frames between 32 and 1920 pixels per side')
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError('Unreadable video frame') from exc
    frame = cv2.imdecode(np.frombuffer(data, np.uint8),cv2.IMREAD_COLOR)
    if frame is None:
        raise ValueError('Unreadable video frame')
    return frame


def render(frame, crop, view, tracks, detailed, aerial_confirmed=False, *, detector='legacy', still=False, binary=False):
    h,w = frame.shape[:2]
    if h*w>9000000:
        raise ValueError('Video resolution exceeds 9 megapixels')
    quality = capture_quality(frame)
    usable = not quality['issues']
    result = inspect_frame(frame, crop, view, tracks, detailed, aerial_confirmed, usable=usable, detector=detector, still=still)
    if result['mode'] in ('apple', 'soy_seedlings'):
        result['detector'] = detector
    if max(h,w)>1120:
        frame = cv2.resize(frame,None,fx=1120/max(h,w),fy=1120/max(h,w),interpolation=cv2.INTER_AREA)
    ok,jpeg = cv2.imencode('.jpg',frame,[cv2.IMWRITE_JPEG_QUALITY,78])
    if not ok:
        raise ValueError('Could not encode the output frame')
    return dict(result, quality=quality, still=still, analysis_skipped=not usable, image=jpeg.tobytes() if binary else base64.b64encode(jpeg).decode('ascii'),
                width=frame.shape[1], height=frame.shape[0])


def pack_frame(result, seconds):
    """One message per frame, so metadata cannot drift away from its JPEG."""
    meta = {k: v for k, v in result.items() if k != 'image'}
    meta.update(type='frame', seconds=seconds)
    header = json.dumps(meta, separators=(',', ':'), allow_nan=False).encode('utf-8')
    return b''.join((struct.pack('!I', len(header)), header, result['image']))


def live_router(camera_frame):
    router=APIRouter()
    slots=asyncio.Semaphore(2)

    @router.websocket('/ws/crop-live')
    async def session(socket:WebSocket):
        origin=socket.headers.get('origin')
        if origin and urlparse(origin).hostname != socket.url.hostname:
            await socket.close(code=1008)
            return
        await socket.accept()
        if slots.locked():
            await socket.send_json(dict(type='error',message='Both live processors are busy. Try again shortly.'))
            await socket.close(code=1013)
            return
        async with slots:
            playback=None
            try:
                opts=await asyncio.wait_for(socket.receive_json(),20)
                if not isinstance(opts,dict):
                    raise ValueError('Select a video source')
                binary = opts.get('transport') == 'jpeg-v1'
                source=opts.get('source')
                crop=opts.get('crop','apple')
                view=opts.get('view','crop')
                detailed=opts.get('detail') is True
                detector=opts.get('detector','legacy')
                if detector not in ('legacy','orchard','orchard-v2','soy-seedlings'):
                    raise ValueError('Unsupported crop detector')
                aerial_confirmed=opts.get('aerial_confirmed') is True
                if source=='sample':
                    item=sample_by_id(str(opts.get('sample','')))
                    playback=await asyncio.to_thread(SamplePlayback,item)
                    crop=item['crop']
                    if view == 'seedling':
                        aerial_confirmed = item.get('verified_view') == 'nadir_uav_seedlings'
                    else:
                        aerial_confirmed = item.get('verified_view') == 'nadir_uav'
                        view = 'harvest' if item['id'] == 'soybean-harvest' else ('plant' if view == 'plant' else 'crop')
                if source not in ('sample','file','camera') or crop not in ('apple','soybean','other') or view not in ('crop','harvest','plant','seedling'):
                    raise ValueError('Unsupported video source or crop')
                if view == 'seedling' and crop != 'soybean':
                    raise ValueError('Seedling view requires soybean')
                motion_tracking = (crop == 'apple' and view != 'plant' and detector == 'orchard-v2'
                                   or crop == 'soybean' and view == 'seedling' and detector == 'soy-seedlings')
                if motion_tracking:
                    tracks = FruitTracker(confirmation_hits=FRUIT_CONFIRMATION_HITS)
                else:
                    tracks = TrackCounter()
                start=time.monotonic()
                await socket.send_json(dict(type='ready',crop=crop))
                while True:
                    packet=await asyncio.wait_for(socket.receive(),60)
                    if packet['type']=='websocket.disconnect':
                        return
                    reference = {}
                    if source=='file':
                        frame=await asyncio.to_thread(decode_jpeg,packet.get('bytes'))
                        stamp=None
                    else:
                        if packet.get('text')!='next':
                            raise ValueError('Invalid frame request')
                        if playback:
                            frame,stamp,reference=await asyncio.to_thread(playback.read)
                            if frame is None:
                                await socket.send_json(dict(type='end'))
                                break
                        else:
                            frame=await asyncio.to_thread(camera_frame)
                            if frame is None:
                                raise ValueError('No camera frame. Connect the camera in Drone Control.')
                            stamp=time.monotonic()-start
                    result = await asyncio.to_thread(render, frame, crop, view, tracks, detailed,
                                                     aerial_confirmed, detector=detector,
                                                     still=bool(playback and playback.still), binary=binary)
                    if result['mode'] in ('apple', 'soy_seedlings'):
                        result.update(reference)
                    if binary:
                        await socket.send_bytes(pack_frame(result, stamp))
                    else:
                        await socket.send_json(dict(result, type='frame', seconds=stamp))
            except (WebSocketDisconnect, ConnectionClosed):
                return
            except (ValueError, HTTPException, RuntimeError, cv2.error, asyncio.TimeoutError) as exc:
                message=getattr(exc,'detail',None) or str(exc) or 'Live stream timed out'
                try:
                    await socket.send_json(dict(type='error',message=message))
                except (WebSocketDisconnect, ConnectionClosed, RuntimeError):
                    pass
            finally:
                if playback:
                    playback.close()
                try:
                    await socket.close()
                except (WebSocketDisconnect, ConnectionClosed, RuntimeError):
                    pass
    return router

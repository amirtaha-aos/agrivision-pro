"""Independent, bounded monitoring endpoints; no shared detector mode changes."""
import json
import math
import os
import tempfile
import threading
import time
import zipfile
from io import BytesIO

import cv2
import numpy as np
from PIL import Image, UnidentifiedImageError
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from pydantic import ValidationError

from crop_monitoring import MonitoringContext, STAGES, SOURCES, analyze_frame, monitoring_plan, report
from monitoring_history import MergeRequest, CompareRequest, merge_reports, compare_reports
from prepare_rgb_survey import prepare_video
from vision_core import encode_image_to_base64

_slots = threading.BoundedSemaphore(2)
MAX_IMAGE = 24 * 1024 * 1024
MAX_VIDEO = 512 * 1024 * 1024

def parse_context(raw):
    try:
        return MonitoringContext.model_validate_json(raw)
    except ValidationError as exc:
        # Do not return raw request values or non-JSON ValueError objects.
        raise HTTPException(422, detail=json.loads(exc.json(include_input=False, include_context=False))) from exc

def decode_upload_bytes(content):
    if len(content) > MAX_IMAGE:
        raise HTTPException(413, 'Image exceeds 24 MiB')
    try:
        with Image.open(BytesIO(content)) as header:
            if header.width * header.height > 32000000:
                raise HTTPException(413, 'Image exceeds 32 megapixels')
            # EXIF orientation is applied by OpenCV's default colour decode.
        frame = cv2.imdecode(np.frombuffer(content, np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            raise ValueError('Unreadable image')
    except (ValueError, UnidentifiedImageError, OSError, cv2.error, Image.DecompressionBombError) as exc:
        raise HTTPException(400, 'Unreadable or oversized image') from exc
    return frame


def make_monitoring_router(raw_camera_frame):
    router = APIRouter(prefix='/api/monitoring', tags=['Crop monitoring'])

    @router.get('/catalog')
    def catalog():
        return dict(crops={crop: [dict(id=s[0], label=s[1]) for s in stages] for crop, stages in STAGES.items()}, sources=SOURCES)

    @router.post('/plan')
    def plan(context: MonitoringContext):
        return report(context, [], {'media_type': 'planning_only'})

    @router.post('/merge')
    def merge(request: MergeRequest):
        try:
            return merge_reports(request)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.post('/compare')
    def compare(request: CompareRequest):
        try:
            return compare_reports(request)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.post('/image')
    def image(file: UploadFile = File(...), context: str = Form(...)):
        ctx = parse_context(context)
        content = file.file.read(MAX_IMAGE + 1)
        frame = decode_upload_bytes(content)
        return one_frame(frame, ctx, {'media_type': 'image', 'filename': file.filename})

    def one_frame(frame, ctx, source):
        if not _slots.acquire(blocking=False):
            raise HTTPException(429, 'Monitoring is busy; retry shortly')
        try:
            try:
                result, annotated = analyze_frame(frame, ctx)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            payload = report(ctx, [dict(result, frame_index=0)], source)
            payload['preview'] = encode_image_to_base64(annotated, quality=80)
            return payload
        finally:
            _slots.release()

    @router.post('/live')
    def live(context: MonitoringContext):
        # The camera must already have been explicitly started by the operator.
        try:
            frame = raw_camera_frame()
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        if frame is None:
            raise HTTPException(409, 'No fresh camera frame; start the camera in Drone Control')
        return one_frame(frame, context, {'media_type': 'live_frame', 'captured_at_unix': time.time()})

    @router.post('/video')
    def video(file: UploadFile = File(...), context: str = Form(...), max_frames: int = Form(48)):
        ctx = parse_context(context)
        if not 2 <= max_frames <= 180:
            raise HTTPException(422, 'max_frames must be between 2 and 180')
        if not _slots.acquire(blocking=False):
            raise HTTPException(429, 'Monitoring is busy; retry shortly')
        path, cap = None, None
        try:
            with tempfile.NamedTemporaryFile(suffix='.video', delete=False) as tmp:
                path = tmp.name
                size = 0
                while True:
                    chunk = file.file.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_VIDEO:
                        raise HTTPException(413, 'Video exceeds 512 MiB')
                    tmp.write(chunk)
            cap = cv2.VideoCapture(path)
            if not cap.isOpened():
                raise HTTPException(400, 'Unreadable video')
            fps = float(cap.get(cv2.CAP_PROP_FPS))
            count_value = cap.get(cv2.CAP_PROP_FRAME_COUNT)
            if not math.isfinite(fps) or fps <= 0 or not math.isfinite(count_value) or count_value < 1:
                raise HTTPException(400, 'Video needs valid frame count and frame rate; re-encode the file')
            if cap.get(cv2.CAP_PROP_FRAME_WIDTH) * cap.get(cv2.CAP_PROP_FRAME_HEIGHT) > 9000000:
                raise HTTPException(413, 'Video resolution exceeds 9 megapixels; export at 4K or below')
            count = int(count_value)
            indices = np.unique(np.linspace(0, count-1, min(max_frames, count), dtype=int))
            preview_indices = set(indices[np.linspace(0, len(indices)-1, min(4, len(indices)), dtype=int)].tolist())
            frames, failed, previews = [], [], []
            started = time.monotonic()
            for index in indices:
                if time.monotonic() - started > 90:
                    raise HTTPException(408, 'Video analysis exceeded 90 seconds; use a shorter clip')
                if not cap.set(cv2.CAP_PROP_POS_FRAMES, int(index)):
                    failed.append(int(index))
                    continue
                ok, frame = cap.read()
                if not ok:
                    failed.append(int(index))
                    continue
                # Some codecs report a successful seek but return another frame.
                # Never attach the requested frame's GPS to an unverified position.
                next_position = float(cap.get(cv2.CAP_PROP_POS_FRAMES))
                if not math.isfinite(next_position) or abs(next_position - 1 - int(index)) > .5:
                    failed.append(int(index))
                    continue
                if frame.shape[0] * frame.shape[1] > 9000000:
                    raise HTTPException(413, 'Decoded frame exceeds 9 megapixels')
                try:
                    result, annotated = analyze_frame(frame, ctx)
                except ValueError as exc:
                    raise HTTPException(400, str(exc)) from exc
                result.update(frame_index=int(index), timestamp_seconds=round(int(index)/fps, 3))
                frames.append(result)
                if int(index) in preview_indices:
                    previews.append(dict(frame_index=int(index), image=encode_image_to_base64(annotated, quality=65)))
            if not frames:
                raise HTTPException(400, 'No frames could be decoded')
            payload = report(ctx, frames, dict(media_type='video', filename=file.filename, fps=fps,
                source_frame_count=count, duration_seconds=count/fps, sampling='uniform_across_entire_video',
                requested_indices=indices.tolist(), failed_indices=failed))
            payload['previews'] = previews
            return payload
        finally:
            if cap is not None:
                cap.release()
            if path is not None:
                os.unlink(path)
            _slots.release()

    @router.post('/video-survey')
    def video_survey(file: UploadFile = File(...), context: str = Form(...), max_frames: int = Form(180)):
        ctx = parse_context(context)
        if not 3 <= max_frames <= 180:
            raise HTTPException(422, 'max_frames must be between 3 and 180')
        if not _slots.acquire(blocking=False):
            raise HTTPException(429, 'Monitoring is busy; retry shortly')
        archive_path = None
        try:
            with tempfile.TemporaryDirectory(prefix='agrivision-rgb-') as folder:
                from pathlib import Path
                root = Path(folder)
                source_path = root/'source.video'
                with source_path.open('wb') as output:
                    size = 0
                    while True:
                        chunk = file.file.read(1024*1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > MAX_VIDEO:
                            raise HTTPException(413, 'Video exceeds 512 MiB')
                        output.write(chunk)
                try:
                    manifest = prepare_video(source_path, root/'survey', ctx, max_frames)
                except ValueError as exc:
                    raise HTTPException(400, str(exc)) from exc
                if manifest['status'] != 'prepared_not_reconstructed':
                    raise HTTPException(422, 'Fewer than three distinct usable frames. Record a moving, overlapping survey with sharper focus and even lighting.')
                with tempfile.NamedTemporaryFile(suffix='.zip', delete=False) as output:
                    archive_path = output.name
                with zipfile.ZipFile(archive_path, 'w', compression=zipfile.ZIP_STORED) as archive:
                    for path in sorted((root/'survey').rglob('*')):
                        if path.is_file():
                            archive.write(path, str(path.relative_to(root)))
            response = FileResponse(archive_path, media_type='application/zip', filename='rgb-survey-input.zip',
                                    background=BackgroundTask(os.unlink, archive_path))
            archive_path = None  # Response cleanup now owns this temporary artifact.
            return response
        finally:
            if archive_path is not None:
                os.unlink(archive_path)
            _slots.release()

    from real_video_samples import make_sample_router
    router.include_router(make_sample_router(video))
    return router

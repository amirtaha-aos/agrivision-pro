"""Prepare full-resolution RGB video frames for photogrammetry; does not reconstruct a mesh."""
import argparse
import json
import math
import time
from pathlib import Path

import cv2
import numpy as np

from crop_monitoring import MonitoringContext, analyze_frame


def prepare_video(video, project, context, max_frames=180):
    source, destination = Path(video).resolve(strict=True), Path(project).absolute()
    if not 3 <= max_frames <= 180:
        raise ValueError('Select between 3 and 180 candidate frames')
    if source.stat().st_size > 512 * 1024**2:
        raise ValueError('Video exceeds 512 MiB')
    if destination.exists():
        raise ValueError('Use a new output folder; existing files will not be overwritten')
    cap = cv2.VideoCapture(str(source))
    try:
        if not cap.isOpened():
            raise ValueError('Unreadable video')
        fps, count = float(cap.get(cv2.CAP_PROP_FPS)), float(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if not math.isfinite(fps) or fps <= 0 or not math.isfinite(count) or count < 3:
            raise ValueError('Video needs a valid frame rate and at least three frames')
        if cap.get(cv2.CAP_PROP_FRAME_WIDTH) * cap.get(cv2.CAP_PROP_FRAME_HEIGHT) > 9000000:
            raise ValueError('Video resolution exceeds 9 megapixels')
        destination.mkdir()  # Never overwrite a prior survey, including an empty folder.
        images = destination / 'images'
        images.mkdir()
        indices = np.unique(np.linspace(0, int(count)-1, min(max_frames, int(count)), dtype=int))
        accepted, rejected, seen = [], [], set()
        previous_thumbnail = None
        started = time.monotonic()
        quality_context = context.model_copy(update={'roi': None})
        for index in indices:
            if time.monotonic() - started > 120:
                raise ValueError('Frame preparation exceeded 120 seconds; use a shorter video')
            if not cap.set(cv2.CAP_PROP_POS_FRAMES, int(index)):
                rejected.append(dict(frame_index=int(index), reason='seek_failed'))
                continue
            ok, frame = cap.read()
            position = float(cap.get(cv2.CAP_PROP_POS_FRAMES))
            if not ok or not math.isfinite(position) or abs(position-1-int(index)) > .5:
                rejected.append(dict(frame_index=int(index), reason='unverified_frame_position'))
                continue
            if frame.shape[0] * frame.shape[1] > 9000000:
                raise ValueError('Decoded frame exceeds 9 megapixels')
            analysis, _ = analyze_frame(frame, quality_context)
            if not analysis['usable']:
                rejected.append(dict(frame_index=int(index), reason='image_quality', quality=analysis['quality']))
                continue
            thumbnail = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (160, 120)).astype(np.float32) / 255
            # Screening heuristic only. It cannot prove overlap, motion or triangulation quality.
            near_duplicate = previous_thumbnail is not None and float(np.mean(np.abs(thumbnail-previous_thumbnail))) < .015
            if analysis['image_sha256'] in seen or near_duplicate:
                rejected.append(dict(frame_index=int(index), reason='duplicate_or_near_static_view'))
                continue
            name = f'frame_{int(index):08d}.jpg'
            if not cv2.imwrite(str(images/name), frame, [cv2.IMWRITE_JPEG_QUALITY, 95]):
                raise OSError('Failed to write survey frame')
            seen.add(analysis['image_sha256'])
            previous_thumbnail = thumbnail
            accepted.append(dict(filename=f'images/{name}', frame_index=int(index),
                                 timestamp_seconds=round(int(index)/fps, 4),
                                 decoded_image_sha256=analysis['image_sha256'], quality=analysis['quality']))
        manifest = dict(version='1.0', status='prepared_not_reconstructed' if len(accepted) >= 3 else 'insufficient_distinct_frames',
                        context=context.model_dump(mode='json'), fps=fps, source_frame_count=int(count),
                        sampling='uniform_across_entire_video_then_quality_and_similarity_screening',
                        accepted_frames=accepted, rejected_frames=rejected, source_resolution_preserved=True,
                        camera_calibration=None, coordinates_embedded=False, scale_verified=False,
                        thresholds_validated=False, overlap_verified=False,
                        note='FPS timestamps are approximate for variable-frame-rate video. JPEG exports do not carry GPS or camera calibration. Camera locations in context are provenance only; no crop coordinates are assigned. Verify translation, overlap and camera calibration before reconstruction. Three frames are a software minimum, not an adequate field survey.')
        (destination/'survey_manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
        (destination/'README.txt').write_text(
            'RGB VIDEO SURVEY INPUT — NOT A 3D SCAN\n'
            'Review survey_manifest.json and images before using reconstruct_field.py.\n'
            'No GPS, metric scale, calibration, overlap or field accuracy has been verified.\n'
            'Provide calibrated camera information and scale/GCP/checkpoints for quantitative mapping.\n'
            'Do not use these camera views as pest locations or unique plant counts.\n', encoding='utf-8')
        return manifest
    finally:
        cap.release()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('video')
    parser.add_argument('new_project_folder')
    parser.add_argument('--crop', choices=['apple', 'soybean'], required=True)
    parser.add_argument('--observed-on', required=True, help='Actual recording date YYYY-MM-DD')
    parser.add_argument('--max-frames', type=int, default=180)
    args = parser.parse_args()
    ctx = MonitoringContext(crop=args.crop, observed_on=args.observed_on)
    result = prepare_video(args.video, args.new_project_folder, ctx, args.max_frames)
    print(json.dumps(dict(status=result['status'], exported_frames=len(result['accepted_frames']),
                         rejected_frames=len(result['rejected_frames'])), indent=2))
    if result['status'] != 'prepared_not_reconstructed':
        raise SystemExit(2)

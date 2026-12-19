"""Measure live rendering and counts independently of the overlay labels."""
import argparse
import json
from statistics import median, mean
from time import perf_counter

import numpy as np

from apple_fruit_tracking import FruitTracker, FRUIT_CONFIRMATION_HITS
from apple_fruit_video_evaluation import match_frame
from live_crop_stream import SamplePlayback, pack_frame, render
from real_video_samples import sample_by_id

SAMPLES = ('apple-mots-tracking', 'apple-mots-uav', 'soybean-seedling-plot')


def evaluate(sample_id, detail=False):
    item = sample_by_id(sample_id)
    soy = item['crop'] == 'soybean'
    detector = 'soy-seedlings' if soy else 'orchard-v2'
    tracks = FruitTracker(confirmation_hits=FRUIT_CONFIRMATION_HITS)
    playback = SamplePlayback(item)
    costs, sizes, errors = [], [], []
    predicted = labelled = matched = boxed = 0
    if playback.reference is None:
        playback.close()
        raise ValueError(f'No annotations installed for {sample_id}')
    try:
        while True:
            frame, stamp, truth = playback.read()
            if frame is None:
                break
            last_reference = truth['reference_visible']
            started = perf_counter()
            result = render(frame, item['crop'], 'seedling' if soy else 'crop', tracks,
                            detail and not soy, item.get('verified_view') == 'nadir_uav_seedlings',
                            detector=detector, still=playback.still, binary=True)
            costs.append(1000 * (perf_counter() - started))
            sizes.append(len(pack_frame({**result, **truth}, stamp)))
            if result['visible'] is None:
                continue
            errors.append(abs(result['visible'] - truth['reference_visible']))
            if 'reference_boxes' in truth:
                boxes = np.asarray([entry['box'] for entry in truth['reference_boxes']]).reshape(-1, 4)
                matched += len(match_frame(result['objects'], boxes))
                predicted += result['visible']
                labelled += len(boxes)
                boxed += 1
        if not costs or playback.index < len(playback.reference):
            raise ValueError('Recording ended before its annotated sequence')
        return dict(sample=sample_id, detector=detector, detailed=detail and not soy,
                    frames=len(costs), evaluated=len(errors), skipped=len(costs)-len(errors),
                    count_mae=mean(errors) if errors else None, boxed_frames=boxed,
                    f1_iou_50=2*matched/(predicted+labelled) if predicted+labelled else None,
                    last_visible=result['visible'], last_reference=last_reference,
                    confirmed_tracks=None if soy else tracks.total,
                    reference_ids=None if soy else len(playback.reference_seen),
                    first_render_ms=costs[0], median_next_render_ms=median(costs[1:]) if len(costs)>1 else None,
                    mean_message_bytes=mean(sizes))
    finally:
        playback.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sample', choices=SAMPLES, action='append')
    parser.add_argument('--detail', action='store_true', help='Use mirrored inference for apple frames')
    args = parser.parse_args()
    for name in args.sample or SAMPLES:
        print(json.dumps(evaluate(name, args.detail), allow_nan=False), flush=True)

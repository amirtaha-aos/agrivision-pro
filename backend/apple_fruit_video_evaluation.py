"""Measure fruit localization, unique counts and identity fragmentation on APPLE_MOTS."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean
import json
from time import perf_counter

import cv2
import numpy as np
import torch
from scipy.optimize import linear_sum_assignment

from apple_fruit_detector import AppleFruitNet, predict_boxes
from apple_fruit_tracking import FRUIT_CONFIRMATION_HITS, FruitTracker
from live_crop_vision import TrackCounter, apple_detections
from rgb_illumination import capture_quality
from train_apple_fruit_uav import load_frames


def normalized_reference(item, image):
    height, width = image.shape[:2]
    boxes = np.asarray(item.boxes).reshape(-1, 4).astype(float)
    boxes[:, 2:] += boxes[:, :2]
    return boxes / [width, height, width, height]


def match_frame(detections, reference):
    if not detections or not len(reference):
        return []
    predicted = np.asarray([d['box'] for d in detections])
    intersection = (np.minimum(predicted[:, None, 2:], reference[None, :, 2:])
                    - np.maximum(predicted[:, None, :2], reference[None, :, :2])).clip(0).prod(axis=2)
    union = ((predicted[:, 2:] - predicted[:, :2]).prod(axis=1)[:, None]
             + (reference[:, 2:] - reference[:, :2]).prod(axis=1)[None, :] - intersection)
    iou = intersection / np.maximum(union, 1e-9)
    # A large invalid cost makes the assignment maximize the number of valid links.
    choice = np.where(iou >= .5, 1 - iou, 1e5)
    return [(int(i), int(j)) for i, j in zip(*linear_sum_assignment(choice)) if iou[i, j] >= .5]


def summarize_identity(association, confirmed_ids):
    truth_ids = sorted({label for count in association.values() for label in count})
    predicted_ids = sorted(confirmed_ids)
    weights = np.array([[association[track].get(label, 0) for label in truth_ids]
                        for track in predicted_ids], dtype=int).reshape(len(predicted_ids), len(truth_ids))
    rows, cols = linear_sum_assignment(-weights)
    identity_tp = int(weights[rows, cols].sum())
    proven_links = Counter()
    for identifier in predicted_ids:
        matches = association[identifier]
        if matches:
            dominant, hits = matches.most_common(1)[0]
            if hits >= 2:
                proven_links[dominant] += 1
    duplicates = sum(max(0, count - 1) for count in proven_links.values())
    return dict(identity_tp=identity_tp, duplicate_ids_with_repeated_evidence=duplicates,
                reference_ids_with_supported_counts=len(proven_links),
                confirmed_ids_without_repeated_reference_match=len(predicted_ids)-sum(proven_links.values()))


def measure(detector_frames, settings):
    tracker = TrackCounter() if settings is None else FruitTracker(**settings)
    association = defaultdict(Counter)
    confirmed_ids = set()
    reference_ids = set()
    true_instances = predicted_instances = matched = confirmed_instances = 0
    counts = []
    frames = []
    prior_truth_to_track = {}
    switches = 0
    for item, image, skip, reference, original in detector_frames:
        reference_ids.update(item.track_ids)
        if skip:
            tracker.skip_frame()
            frames.append(dict(frame=int(item.image.stem), skipped=True, count=tracker.total,
                               reference_visible=len(reference), reference_unique=len(reference_ids)))
            continue
        detections = [dict(d) for d in original]
        if settings is None:
            tracker.update(detections)
        else:
            tracker.update(detections, frame=image)
        reference_instances = len(reference)
        true_instances += reference_instances
        predicted_instances += len(detections)
        counts.append(abs(len(detections) - reference_instances))
        matches = match_frame(detections, reference)
        matched += len(matches)
        confirmed_ids.update(d['id'] for d in detections if d['confirmed'])
        confirmed_instances += sum(d['confirmed'] for d in detections)
        for index, label_index in matches:
            detection = detections[index]
            if not detection['confirmed']:
                continue
            label = item.track_ids[label_index]
            identifier = detection['id']
            association[identifier][label] += 1
            previous = prior_truth_to_track.get(label)
            if previous is not None and previous != identifier:
                switches += 1
            prior_truth_to_track[label] = identifier
        frames.append(dict(frame=int(item.image.stem), skipped=False, visible=len(detections),
                           reference_visible=reference_instances, matched=len(matches), count=tracker.total,
                           reference_unique=len(reference_ids)))
    identity = summarize_identity(association, confirmed_ids)
    return dict(
        analyzed=len(counts), skipped=len(frames)-len(counts), reference_visible_instances=true_instances,
        predicted_instances=predicted_instances, matched=matched,
        precision=matched/max(1, predicted_instances), recall=matched/max(1, true_instances),
        detection_f1=2*matched/max(1, predicted_instances+true_instances),
        visible_count_mae=mean(counts) if counts else None,
        cumulative_unique_reference=len(reference_ids), cumulative_tracks=tracker.total,
        cumulative_count_abs_error=abs(tracker.total-len(reference_ids)),
        id_switches=switches, identity_f1=2*identity['identity_tp']/max(1, true_instances+confirmed_instances),
        **identity, frames=frames,
    )


def run_detections(items, video, models):
    cap = cv2.VideoCapture(str(video)) if video else None
    results = {name: [] for name in models}
    try:
        for item in items:
            if cap is None:
                image = item.pixels()
            else:
                ok, image = cap.read()
                if not ok:
                    raise ValueError(f'Video ended before original frame {item.image.name}')
            skip = bool(capture_quality(image)['issues'])
            reference = normalized_reference(item, image)
            for name, detector in models.items():
                detections = [] if skip else detector(image)
                results[name].append((item, image, skip, reference, detections))
        if cap is not None and cap.grab():
            raise ValueError('Video has more frames than the reference interval')
    finally:
        if cap is not None:
            cap.release()
    return results


def model_loader(path, *, detail=False):
    model = AppleFruitNet()
    state = torch.load(path, map_location='cpu', weights_only=True)
    model.load_state_dict(state['state_dict'])
    model.eval()
    threshold = state['score_threshold']

    def detect(frame):
        return [dict(box=box.tolist(), confidence=score) for box, score in predict_boxes(model, frame, threshold, detail=detail)]

    return detect


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset', type=Path)
    parser.add_argument('--sequence', required=True)
    parser.add_argument('--first', required=True, type=int)
    parser.add_argument('--count', required=True, type=int)
    parser.add_argument('--video', type=Path)
    parser.add_argument('--weights-v1', type=Path, required=True)
    parser.add_argument('--weights-v2', type=Path)
    parser.add_argument('--detail', action='store_true', help='Also evaluate mirrored inference for the newest supplied orchard weights')
    parser.add_argument('--legacy', action='store_true')
    parser.add_argument('--compare-tracker-settings', action='store_true')
    parser.add_argument('--gap', type=int, default=15)
    parser.add_argument('--hits', type=int, default=FRUIT_CONFIRMATION_HITS)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    torch.set_num_threads(4)
    cv2.setNumThreads(2)
    items = [frame for frame in load_frames(args.dataset, [args.sequence])
             if args.first <= int(frame.image.stem) < args.first + args.count]
    if [int(frame.image.stem) for frame in items] != list(range(args.first, args.first+args.count)):
        parser.error('The complete consecutive image/mask interval is required')
    models = {'orchard_v1': model_loader(args.weights_v1)}
    if args.weights_v2:
        models['orchard_v2'] = model_loader(args.weights_v2)
    if args.detail:
        name = 'orchard_v2_detail' if args.weights_v2 else 'orchard_v1_detail'
        models[name] = model_loader(args.weights_v2 or args.weights_v1, detail=True)
    if args.legacy:
        models['legacy'] = apple_detections
    started = perf_counter()
    detector_frames = run_detections(items, args.video, models)
    output = {}
    settings = dict(max_gap=args.gap, confirmation_hits=args.hits)
    for name, rows in detector_frames.items():
        output[name] = measure(rows, None)
        if name != 'legacy':
            output[name+'_motion'] = measure(rows, settings)
    if args.compare_tracker_settings:
        newest = 'orchard_v2' if args.weights_v2 else 'orchard_v1'
        for label, options in {
            'motion_two_hits':dict(max_gap=15, confirmation_hits=2),
            'motion_four_hits':dict(max_gap=15, confirmation_hits=4),
            'motion_five_hits':dict(max_gap=15, confirmation_hits=5),
            'motion_six_hits':dict(max_gap=15, confirmation_hits=6),
            'motion_long_gap':dict(max_gap=24, confirmation_hits=3),
            'global_only':dict(max_gap=15, confirmation_hits=3, local_motion=False),
        }.items():
            output[label] = measure(detector_frames[newest], options)
    report = dict(source='https://zenodo.org/records/5939726', sequence=args.sequence,
                  source_frames=[args.first, args.first+args.count-1], capture_quality_gate=True,
                  match_iou=.5, repeated_identity_evidence_min_frames=2,
                  scope='Annotated foreground apples in one pass; background fruit may be visible but unlabelled.',
                  motion_settings=settings, elapsed_seconds=perf_counter()-started, comparisons=output)
    args.output.write_text(json.dumps(report,indent=2)+'\n')
    for name, data in output.items():
        print(name, {field: round(data[field], 3) if isinstance(data[field], float) else data[field]
                     for field in ('analyzed','detection_f1','visible_count_mae','cumulative_tracks',
                                   'cumulative_unique_reference','duplicate_ids_with_repeated_evidence',
                                   'id_switches','identity_f1')}, flush=True)


if __name__ == '__main__':
    main()

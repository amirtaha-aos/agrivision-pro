"""Benchmark live apple detection against local xywh box annotations.

Pass a JSON array with file and boxes fields. Relative image paths are
resolved beside the manifest. Additional provenance fields are copied
into the result so the same image subset can be evaluated again.
"""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import mean, median
from time import perf_counter

import cv2
import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import maximum_bipartite_matching

from live_crop_vision import apple_detections
from rgb_illumination import capture_quality


def score_boxes(detections, boxes, width, height):
    predicted = np.asarray([item['box'] for item in detections]).reshape(-1, 4)
    predicted = predicted * [width, height, width, height]
    reference = np.asarray(boxes, dtype=float).reshape(-1, 4)
    reference[:, 2:] += reference[:, :2]
    overlap_lo = np.maximum(predicted[:, None, :2], reference[None, :, :2])
    overlap_hi = np.minimum(predicted[:, None, 2:], reference[None, :, 2:])
    intersection = np.maximum(0, overlap_hi - overlap_lo).prod(axis=2)
    predicted_area = (predicted[:, 2:] - predicted[:, :2]).prod(axis=1)
    reference_area = (reference[:, 2:] - reference[:, :2]).prod(axis=1)
    union = predicted_area[:, None] + reference_area[None, :] - intersection
    iou = intersection / np.maximum(1, union)
    matches = maximum_bipartite_matching(csr_matrix(iou >= .5), perm_type='column')
    return dict(predicted=len(predicted), annotated=len(reference), matched=int((matches >= 0).sum()))


def benchmark_frame(record, folder):
    path = folder / record['file']
    frame = cv2.imread(str(path))
    if frame is None:
        raise ValueError(f'Cannot decode {path}')
    height, width = frame.shape[:2]
    measurements = {}
    for mode in ('fast', 'detail'):
        start = perf_counter()
        detections = apple_detections(frame, detailed=mode == 'detail')
        seconds = perf_counter() - start
        measurements[mode] = dict(score_boxes(detections, record['boxes'], width, height), ms=1000*seconds)
    result = {key: value for key, value in record.items() if key != 'boxes'}
    return dict(result, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                quality_issues=capture_quality(frame)['issues'], modes=measurements)


def summarize(rows, mode):
    if not rows:
        return None
    measures = [row['modes'][mode] for row in rows]
    matches = sum(row['matched'] for row in measures)
    annotated = sum(row['annotated'] for row in measures)
    predicted = sum(row['predicted'] for row in measures)
    return dict(
        frames=len(rows), annotated=annotated, predicted=predicted, matched=matches,
        precision=matches/predicted if predicted else None,
        recall=matches/annotated if annotated else None,
        f1=2*matches/(annotated+predicted) if annotated+predicted else None,
        count_mae=mean(abs(row['predicted']-row['annotated']) for row in measures),
        median_ms=median(row['ms'] for row in measures),
    )


def main():
    import torch

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--source', required=True)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(4)
    records = json.loads(args.manifest.read_text())
    if not records:
        parser.error('The annotation manifest is empty')
    rows = [benchmark_frame(record, args.manifest.parent) for record in records]
    accepted = [row for row in rows if not row['quality_issues']]
    summaries = {
        subset: {mode: summarize(items, mode) for mode in ('fast', 'detail')}
        for subset, items in (('all', rows), ('usable', accepted))
    }
    weights = Path(__file__).with_name('yolov8n.pt')
    report = dict(
        source=args.source, box_match_iou=.5, weights_sha256=hashlib.sha256(weights.read_bytes()).hexdigest(),
        summaries=summaries, quality_issues=dict(Counter(issue for row in rows for issue in row['quality_issues'])),
        frames=rows,
    )
    args.output.write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps(summaries, indent=2))


if __name__ == '__main__':
    main()

"""Train and benchmark AgriVision's fruit detector on local APPLE_MOTS files."""
import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import random
from statistics import mean
from time import perf_counter

import cv2
import numpy as np
import torch
from torch.nn import functional as F

from apple_detection_evaluation import score_boxes, summarize
from apple_fruit_detector import AppleFruitNet, MAX_SIDE, STRIDE, TILE_SIZE, frame_tiles, predict_boxes, resize_frame, to_tensor


@dataclass
class Frame:
    image: Path
    mask: Path
    sequence: str
    sha256: str
    boxes: list
    track_ids: list

    def pixels(self):
        image = cv2.imread(str(self.image))
        if image is None:
            raise ValueError(f'Unreadable frame {self.image}')
        return image


def load_frames(root, sequences):
    frames = []
    for sequence in sequences:
        folder = root / ('train' if int(sequence) <= 5 else 'testing')
        images = sorted((folder / 'images' / sequence).glob('*.png'))
        if not images:
            raise ValueError(f'No images for sequence {sequence}')
        for image in images:
            mask_file = folder / 'instances' / sequence / image.name
            mask = cv2.imread(str(mask_file), cv2.IMREAD_UNCHANGED)
            if mask is None or mask.dtype != np.uint16 or mask.ndim != 2:
                raise ValueError(f'Expected uint16 MOTS instance mask at {mask_file}')
            ys, xs = np.nonzero(mask // 1000 == 1)
            track_ids, inv = np.unique(mask[ys, xs], return_inverse=True)
            lo = np.full((len(track_ids), 2), max(mask.shape))
            hi = np.zeros_like(lo)
            np.minimum.at(lo, inv, np.column_stack((xs, ys)))
            np.maximum.at(hi, inv, np.column_stack((xs, ys)))
            boxes = np.column_stack((lo, hi-lo+1)).tolist()
            frames.append(Frame(image, mask_file, sequence, hashlib.sha256(image.read_bytes()).hexdigest(),
                                boxes, track_ids.tolist()))
    return frames


def make_training_tiles(frames, *, max_side=MAX_SIDE):
    tiles = []
    for item in frames:
        raw = item.pixels()
        frame = resize_frame(raw, max_side)
        h, w = frame.shape[:2]
        raw_h, raw_w = raw.shape[:2]
        boxes = np.asarray(item.boxes, dtype=np.float32).reshape(-1, 4)
        boxes *= [w/raw_w, h/raw_h, w/raw_w, h/raw_h]
        for pixels, x, y in frame_tiles(frame):
            relative = boxes - [x, y, 0, 0]
            center = relative[:, :2] + relative[:, 2:] / 2
            valid = ((center >= 1) & (center < TILE_SIZE - 1)).all(axis=1)
            # Edge padding and areas outside labeled crowns still provide negative examples.
            tiles.append((pixels.copy(), relative[valid].astype(np.float32)))
    return tiles


def encode(boxes, heatmap, geometry):
    for x, y, w, h in boxes:
        cx, cy = (x+w/2)/STRIDE, (y+h/2)/STRIDE
        col, row = int(cx), int(cy)
        if not (0 <= row < heatmap.shape[0] and 0 <= col < heatmap.shape[1]):
            continue
        radius = min(5, max(1, int(min(w, h) / (3 * STRIDE))))
        start_x, end_x = max(0, col-radius), min(heatmap.shape[1], col+radius+1)
        start_y, end_y = max(0, row-radius), min(heatmap.shape[0], row+radius+1)
        gy, gx = np.ogrid[start_y:end_y, start_x:end_x]
        gaussian = np.exp(-2 * ((gx-col)**2 + (gy-row)**2) / radius**2)
        target = heatmap[start_y:end_y, start_x:end_x]
        np.maximum(target, gaussian, out=target)
        geometry[:, row, col] = [cx-col, cy-row, np.log(max(1, w)/STRIDE), np.log(max(1, h)/STRIDE)]


def make_batch(tiles, rng, device):
    size = TILE_SIZE // STRIDE
    images = []
    heat = np.zeros((len(tiles), 1, size, size), dtype=np.float32)
    geometry = np.zeros((len(tiles), 4, size, size), dtype=np.float32)
    for index, (frame, boxes) in enumerate(tiles):
        if rng.random() < .5:
            frame = np.flip(frame, axis=1)
            boxes = boxes.copy()
            boxes[:, 0] = TILE_SIZE - boxes[:, 0] - boxes[:, 2]
        images.append(frame)
        encode(boxes, heat[index, 0], geometry[index])
    pixels = to_tensor(images, device)
    contrast = torch.from_numpy(rng.uniform(.82, 1.18, (len(tiles), 1, 1, 1)).astype(np.float32)).to(device)
    pixels.mul_(contrast).clamp_(0, 1)
    return pixels, torch.from_numpy(heat).to(device), torch.from_numpy(geometry).to(device)


def detector_loss(logits, geometry, heat, expected_geometry):
    positive = heat == 1
    probability = logits.sigmoid()
    weight = torch.where(positive, (1-probability)**2, probability**2*(1-heat)**4)
    classification = (weight * F.binary_cross_entropy_with_logits(logits, positive.float(), reduction='none')).sum()
    predicted_geometry = torch.cat((geometry[:, :2].sigmoid(), geometry[:, 2:]), dim=1)
    regression = (F.smooth_l1_loss(predicted_geometry, expected_geometry, reduction='none') * positive).sum()
    return (classification + regression) / positive.sum().clamp(min=1)


def score_candidates(frames, model, thresholds, *, compare_legacy=False):
    if compare_legacy:
        from live_crop_vision import apple_detections
    rows = []
    for item in frames:
        image = item.pixels()
        height, width = image.shape[:2]
        start = perf_counter()
        proposals = predict_boxes(model, image, min(thresholds))
        ms = 1000*(perf_counter()-start)
        measurements = {}
        for threshold in thresholds:
            boxes = [dict(box=box) for box, score in proposals if score >= threshold]
            measurements[str(threshold)] = dict(score_boxes(boxes, item.boxes, width, height), ms=ms)
        if compare_legacy:
            start = perf_counter()
            detections = apple_detections(image, detailed=False)
            measurements['legacy'] = dict(score_boxes(detections, item.boxes, width, height),
                                          ms=1000*(perf_counter()-start))
        rows.append(dict(file=item.image.name, sequence=item.sequence, sha256=item.sha256, modes=measurements))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset', type=Path)
    parser.add_argument('--train', nargs='+', required=True)
    parser.add_argument('--validation', nargs='+', required=True)
    parser.add_argument('--test', nargs='+', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--epochs', type=int, default=16)
    parser.add_argument('--threads', type=int, default=6)
    parser.add_argument('--device', default='cpu')
    args = parser.parse_args()
    if args.epochs < 1:
        parser.error('At least one epoch is required')
    sequences = [*args.train, *args.validation, *args.test]
    if len(set(sequences)) != len(sequences):
        parser.error('Training, validation and test sequence IDs must be disjoint')
    cv2.setNumThreads(1)
    torch.set_num_threads(args.threads)
    torch.manual_seed(787)
    random.seed(787)
    rng = np.random.default_rng(787)

    train = load_frames(args.dataset, args.train)
    validation = load_frames(args.dataset, args.validation)
    test = load_frames(args.dataset, args.test)
    if any(a & b for a, b in (({r.sha256 for r in train}, {r.sha256 for r in validation + test}),
                               ({r.sha256 for r in validation}, {r.sha256 for r in test}))):
        parser.error('An identical image appears in separate splits')
    tiles = make_training_tiles(train)
    print(f'Training on {len(train)} frames with {sum(len(r.boxes) for r in train)} labeled fruits and {len(tiles)} tiles.', flush=True)
    model = AppleFruitNet().to(args.device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=.002)
    loss_history = []
    started = perf_counter()
    for epoch in range(args.epochs):
        shuffle = rng.permutation(len(tiles))
        model.train()
        losses = []
        for start in range(0, len(tiles), 24):
            pixels, heat, geometry = make_batch([tiles[i] for i in shuffle[start:start+24]], rng, args.device)
            prediction = model(pixels)
            loss = detector_loss(*prediction, heat, geometry)
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            losses.append(float(loss.detach()))
        loss_history.append(mean(losses))
        print(f'epoch {epoch+1}/{args.epochs} loss {loss_history[-1]:.4f}', flush=True)
    training_seconds = perf_counter() - started
    model = model.cpu().eval()
    thresholds = [.08, .12, .16, .20, .26, .34, .42, .50, .60]
    val_rows = score_candidates(validation, model, thresholds)
    validation_metrics = {threshold: summarize(val_rows, str(threshold)) for threshold in thresholds}
    threshold = max(thresholds, key=lambda score: (
        validation_metrics[score]['f1'] or 0, -validation_metrics[score]['count_mae'])
    )
    test_rows = score_candidates(test, model, [threshold], compare_legacy=True)
    test_summary = {name: summarize(test_rows, slot) for name, slot in (
        ('orchard', str(threshold)), ('legacy', 'legacy'),
    )}
    args.output.mkdir(parents=True, exist_ok=True)
    weights = args.output / 'apple_fruit_uav.pt'
    torch.save(dict(state_dict=model.state_dict(), score_threshold=threshold), weights)
    summary = dict(
        source='https://zenodo.org/records/5939726', dataset_license='CC BY 4.0',
        architecture='AgriVision RGB stride-four heatmap and bounding-box regression',
        training_seconds=training_seconds, epochs=args.epochs, training_loss=loss_history,
        box_match_iou=.5, score_threshold=threshold, device=args.device,
        splits={name: dict(sequences=splits, frames=len(items), apple_instances=sum(len(f.boxes) for f in items))
                for name, splits, items in (
                    ('train', args.train, train), ('validation', args.validation, validation), ('test', args.test, test),
                )},
        validation_metrics=validation_metrics, test_summary=test_summary,
        weights_sha256=hashlib.sha256(weights.read_bytes()).hexdigest(),
        test_frames=test_rows,
    )
    (args.output / 'apple_fruit_uav_evaluation.json').write_text(json.dumps(summary, indent=2)+'\n')
    print(json.dumps(test_summary, indent=2), flush=True)


if __name__ == '__main__':
    main()

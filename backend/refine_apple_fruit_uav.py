"""Fine-tune the orchard detector for fruit localization on labeled APPLE_MOTS passes."""
import argparse
import hashlib
import json
from pathlib import Path
from statistics import mean
from time import perf_counter

import cv2
import numpy as np
import torch
from torch.nn import functional as F

from apple_detection_evaluation import summarize
from apple_fruit_detector import AppleFruitNet, STRIDE, TILE_SIZE, to_tensor
from train_apple_fruit_uav import encode, load_frames, make_training_tiles, score_candidates


def augmented_batch(tiles, rng, device):
    size = TILE_SIZE // STRIDE
    images = []
    heat = np.zeros((len(tiles), 1, size, size), dtype=np.float32)
    geometry = np.zeros((len(tiles), 4, size, size), dtype=np.float32)
    for index, (frame, boxes) in enumerate(tiles):
        scale = rng.uniform(.82, 1.20)
        affine = cv2.getRotationMatrix2D((TILE_SIZE / 2, TILE_SIZE / 2), 0, scale)
        frame = cv2.warpAffine(frame, affine, (TILE_SIZE, TILE_SIZE), borderMode=cv2.BORDER_REFLECT_101)
        boxes = boxes * scale
        boxes[:, :2] += affine[:, 2]
        if rng.random() < .5:
            frame = np.flip(frame, axis=1)
            boxes[:, 0] = TILE_SIZE - boxes[:, 0] - boxes[:, 2]
        center = boxes[:, :2] + boxes[:, 2:] / 2
        inside = ((center >= 1) & (center < TILE_SIZE - 1)).all(axis=1)
        images.append(frame)
        encode(boxes[inside], heat[index, 0], geometry[index])
    pixels = to_tensor(images, device)
    gamma = torch.from_numpy(rng.uniform(.72, 1.48, (len(tiles), 1, 1, 1)).astype(np.float32)).to(device)
    gain = torch.from_numpy(rng.uniform(.77, 1.21, (len(tiles), 1, 1, 1)).astype(np.float32)).to(device)
    pixels.pow_(gamma).mul_(gain).clamp_(0, 1)
    return pixels, torch.from_numpy(heat).to(device), torch.from_numpy(geometry).to(device)


def box_bounds(encoded):
    center = encoded[:, :2]
    half_size = encoded[:, 2:].clamp(-1.5, 4).exp() / 2
    return center - half_size, center + half_size


def box_iou_loss(geometry, target, positive):
    pred_lo, pred_hi = box_bounds(geometry)
    truth_lo, truth_hi = box_bounds(target)
    intersection = (torch.minimum(pred_hi, truth_hi) - torch.maximum(pred_lo, truth_lo)).clamp(min=0).prod(1)
    union = (pred_hi - pred_lo).prod(1) + (truth_hi - truth_lo).prod(1) - intersection
    enclosing = (torch.maximum(pred_hi, truth_hi) - torch.minimum(pred_lo, truth_lo)).prod(1)
    giou_loss = 1 - intersection / union + (enclosing - union) / enclosing
    return (giou_loss * positive[:, 0]).sum()


def loss_with_localization(logits, geometry, heat, target):
    positive = heat == 1
    probability = logits.sigmoid()
    weight = torch.where(positive, (1-probability)**2, probability**2*(1-heat)**4)
    classification = (weight * F.binary_cross_entropy_with_logits(logits, positive.float(), reduction='none')).sum()
    predicted = torch.cat((geometry[:, :2].sigmoid(), geometry[:, 2:]), dim=1)
    compact = F.smooth_l1_loss(predicted, target, reduction='none')
    regression = (compact * positive).sum() + 1.5 * box_iou_loss(predicted, target, positive)
    return (classification + regression) / positive.sum().clamp(min=1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset', type=Path)
    parser.add_argument('--init', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--train', nargs='+', default=['0000', '0002', '0004'])
    parser.add_argument('--validation', nargs='+', default=['0006', '0008'])
    parser.add_argument('--epochs', type=int, default=12)
    parser.add_argument('--device', default='cpu')
    args = parser.parse_args()
    if set(args.train) & set(args.validation) or args.epochs < 1:
        parser.error('Use separate training and validation sequences and at least one epoch')
    cv2.setNumThreads(1)
    torch.set_num_threads(4)
    torch.manual_seed(341)
    rng = np.random.default_rng(341)
    train = list({frame.sha256: frame for frame in load_frames(args.dataset, args.train)}.values())
    validation = load_frames(args.dataset, args.validation)
    if {f.sha256 for f in train} & {f.sha256 for f in validation}:
        parser.error('An identical image appears in training and validation')
    tiles = make_training_tiles(train)
    model = AppleFruitNet()
    previous = torch.load(args.init, map_location='cpu', weights_only=True)
    model.load_state_dict(previous['state_dict'])
    model = model.to(args.device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=.0012)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, args.epochs, eta_min=.0002)
    print(f'Fine-tuning on {len(train)} unique labeled frames and {len(tiles)} tiles', flush=True)
    losses = []
    started = perf_counter()
    for epoch in range(args.epochs):
        shuffle = rng.permutation(len(tiles))
        model.train()
        batch_losses = []
        for start in range(0, len(tiles), 24):
            batch = [tiles[i] for i in shuffle[start:start+24]]
            pixels, heat, geometry = augmented_batch(batch, rng, args.device)
            loss = loss_with_localization(*model(pixels), heat, geometry)
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            batch_losses.append(float(loss.detach()))
        scheduler.step()
        losses.append(mean(batch_losses))
        print(f'epoch {epoch+1}/{args.epochs} loss {losses[-1]:.4f}', flush=True)
    duration = perf_counter() - started
    model = model.cpu().eval()
    thresholds = [.14, .20, .26, .30, .34, .38, .42, .48, .54, .62]
    development = score_candidates(validation, model, thresholds)
    metrics = {score: summarize(development, str(score)) for score in thresholds}
    threshold = max(thresholds, key=lambda score: (metrics[score]['f1'] or 0, -metrics[score]['count_mae']))
    args.output.mkdir(parents=True, exist_ok=True)
    weights = args.output / 'apple_fruit_uav_v2.pt'
    torch.save(dict(state_dict=model.state_dict(), score_threshold=threshold), weights)
    summary = dict(
        source='https://zenodo.org/records/5939726', dataset_license='CC BY 4.0',
        initialization_sha256=hashlib.sha256(args.init.read_bytes()).hexdigest(),
        weights_sha256=hashlib.sha256(weights.read_bytes()).hexdigest(),
        epochs=args.epochs, device=args.device, training_seconds=duration,
        losses=losses, threshold=threshold, training_sequences=args.train, validation_sequences=args.validation,
        training_frames=[dict(file=f.image.name, sequence=f.sequence, sha256=f.sha256,
                              labels=len(f.boxes)) for f in train],
        validation=metrics, selection='Max frame-level F1 at IoU 0.5; ties use lower absolute count error.',
    )
    (args.output / 'apple_fruit_uav_v2_training.json').write_text(json.dumps(summary, indent=2)+'\n')
    print('validation threshold:', threshold, metrics[threshold], flush=True)


if __name__ == '__main__':
    main()

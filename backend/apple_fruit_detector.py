"""RGB apple fruit detection using a stride-four center heatmap."""
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

TILE_SIZE = 256
STRIDE = 4
MAX_SIDE = 1280
WEIGHTS = Path(__file__).parent / 'models' / 'field_research' / 'apple_fruit_uav.pt'


def conv(in_channels, out_channels, *, stride=1, dilation=1):
    return nn.Sequential(
        nn.Conv2d(in_channels, out_channels, 3, stride=stride, padding=dilation,
                  dilation=dilation, bias=False),
        nn.BatchNorm2d(out_channels),
        nn.SiLU(),
    )


class AppleFruitNet(nn.Module):
    def __init__(self):
        super().__init__()
        self.stem = nn.Sequential(conv(3, 16, stride=2), conv(16, 24, stride=2), conv(24, 32))
        self.context = nn.Sequential(conv(32, 32, dilation=2), conv(32, 32, dilation=3))
        self.center = nn.Conv2d(32, 1, 1)
        self.geometry = nn.Conv2d(32, 4, 1)
        nn.init.constant_(self.center.bias, -2.75)

    def forward(self, image):
        local = self.stem(image)
        features = local + self.context(local)
        return self.center(features), self.geometry(features)


def resize_frame(frame, max_side=MAX_SIDE):
    height, width = frame.shape[:2]
    if max(height, width) <= max_side:
        return frame
    scale = max_side / max(height, width)
    return cv2.resize(frame, (round(width * scale), round(height * scale)),
                      interpolation=cv2.INTER_AREA)


def tile_starts(length):
    last = max(0, length - TILE_SIZE)
    steps = max(1, (last + TILE_SIZE - 33) // (TILE_SIZE - 32))
    return sorted(set(round(last * index / steps) for index in range(steps + 1)))


def frame_tiles(frame):
    height, width = frame.shape[:2]
    for y in tile_starts(height):
        for x in tile_starts(width):
            pixels = frame[y:y+TILE_SIZE, x:x+TILE_SIZE]
            h, w = pixels.shape[:2]
            if (h, w) != (TILE_SIZE, TILE_SIZE):
                pixels = cv2.copyMakeBorder(pixels, 0, TILE_SIZE-h, 0, TILE_SIZE-w, cv2.BORDER_REFLECT_101)
            yield pixels, x, y


def to_tensor(pixels, device='cpu'):
    return torch.from_numpy(np.stack(pixels)).to(device).permute(0, 3, 1, 2).float().div_(255)


def decode_batch(logits, geometry, minimum_score):
    conf = logits.sigmoid()
    peaks = (conf == F.max_pool2d(conf, 3, stride=1, padding=1)) & (conf >= minimum_score)
    positions = peaks.nonzero()
    batch, _, rows, columns = positions.T
    encoded = geometry[batch, :, rows, columns]
    centers = (torch.stack((columns, rows), dim=1) + encoded[:, :2].sigmoid()) * STRIDE
    half_sizes = encoded[:, 2:].clamp(-1.5, 4).exp() * (STRIDE / 2)
    boxes = torch.cat((centers - half_sizes, centers + half_sizes), dim=1)
    return positions[:, 0].cpu().numpy(), boxes.cpu().numpy(), conf[batch, 0, rows, columns].cpu().numpy()


@torch.inference_mode()
def predict_boxes(model, frame, score, device='cpu', *, max_side=MAX_SIDE):
    """Return normalized xyxy boxes in the full original frame."""
    frame = resize_frame(frame, max_side)
    height, width = frame.shape[:2]
    tiles = list(frame_tiles(frame))
    boxes, scores = [], []
    for start in range(0, len(tiles), 16):
        group = tiles[start:start+16]
        logits, geometry = model(to_tensor([tile[0] for tile in group], device))
        batches, decoded, confidence = decode_batch(logits, geometry, score)
        for tile_index, box, conf in zip(batches, decoded, confidence):
            _, x, y = group[tile_index]
            x1, y1, x2, y2 = box + (x, y, x, y)
            if not (0 <= (x1+x2)/2 < width and 0 <= (y1+y2)/2 < height):
                continue
            x1, x2 = np.clip((x1, x2), 0, width)
            y1, y2 = np.clip((y1, y2), 0, height)
            boxes.append([float(x1), float(y1), float(x2-x1), float(y2-y1)])
            scores.append(float(conf))
    kept = cv2.dnn.NMSBoxes(boxes, scores, 0, .30) if boxes else []
    return [(np.array((x, y, x+w, y+h)) / (width, height, width, height), scores[index])
            for index in np.asarray(kept, dtype=int).reshape(-1)[:600]
            for x, y, w, h in (boxes[index],)]


@lru_cache(maxsize=2)
def load_detector(version=1):
    weights = WEIGHTS if version == 1 else WEIGHTS.with_name('apple_fruit_uav_v2.pt')
    if not weights.is_file():
        raise RuntimeError('Trained orchard apple weights are unavailable')
    checkpoint = torch.load(weights, map_location='cpu', weights_only=True)
    model = AppleFruitNet()
    model.load_state_dict(checkpoint['state_dict'])
    model.eval()
    return model, float(checkpoint['score_threshold'])


def orchard_detections(frame, version=1):
    model, threshold = load_detector(version)
    return predict_boxes(model, frame, threshold)

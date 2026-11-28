"""Experimental individual soybean seedling detector for overhead RGB."""
from functools import lru_cache
from pathlib import Path

import torch

from apple_fruit_detector import AppleFruitNet, predict_boxes

SOY_MAX_SIDE = 1600
WEIGHTS = Path(__file__).parent / 'models' / 'field_research' / 'soybean_seedlings_uav.pt'


@lru_cache(maxsize=1)
def load_soybean_detector():
    if not WEIGHTS.is_file():
        raise RuntimeError('Trained soybean seedling weights are unavailable')
    data = torch.load(WEIGHTS, map_location='cpu', weights_only=True)
    model = AppleFruitNet()
    model.load_state_dict(data['state_dict'])
    return model.eval(), float(data['score_threshold'])


def detect_seedlings(frame):
    model, threshold = load_soybean_detector()
    return [dict(box=box.tolist(), confidence=round(score, 3), appearance='soy_seedling')
            for box, score in predict_boxes(model, frame, threshold, max_side=SOY_MAX_SIDE)]

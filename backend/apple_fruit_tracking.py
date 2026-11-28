"""Short-range orchard fruit tracking with camera and local image motion."""
from dataclasses import dataclass

import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment

FRUIT_CONFIRMATION_HITS = 5


@dataclass
class FruitTrack:
    box: np.ndarray
    chroma: np.ndarray
    last_seen: int
    observed: int = 1
    counted: bool = False


class FruitTracker:
    """Reassociate fruit through brief occlusions within a continuous camera pass."""

    def __init__(self, *, max_gap=15, confirmation_hits=3, local_motion=True):
        self.max_gap = max_gap
        self.confirmation_hits = confirmation_hits
        self.local_motion = local_motion
        self.total = 0
        self.next_id = 1
        self.frame_index = 0
        self.tracks = {}
        self.previous = None

    def skip_frame(self):
        # A missing measurement never adds a hit or proves that fruit left the scene.
        for track in self.tracks.values():
            if not track.counted:
                track.observed = 0

    @staticmethod
    def grayscale(frame):
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        if max(gray.shape) > 720:
            scale = 720 / max(gray.shape)
            gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        return gray

    @staticmethod
    def camera_motion(previous, current):
        if previous is None or current.shape != previous.shape:
            return None
        points = cv2.goodFeaturesToTrack(previous, maxCorners=700, qualityLevel=.012, minDistance=6)
        if points is None or len(points) < 12:
            return None
        moved, status, _ = cv2.calcOpticalFlowPyrLK(previous, current, points, None, winSize=(21, 21), maxLevel=3)
        if moved is None:
            return None
        back, back_status, _ = cv2.calcOpticalFlowPyrLK(current, previous, moved, None, winSize=(21, 21), maxLevel=3)
        if back is None:
            return None
        good = (status.ravel() == 1) & (back_status.ravel() == 1)
        good &= (np.abs(points - back).reshape(-1, 2).max(axis=1) <= 1.6)
        source = points.reshape(-1, 2)[good]
        target = moved.reshape(-1, 2)[good]
        if len(source) < 12:
            return None
        affine, valid = cv2.estimateAffinePartial2D(source, target, method=cv2.RANSAC,
                                                     ransacReprojThreshold=2.8, maxIters=600)
        if affine is None or int(valid.sum()) < max(10, .32 * len(source)):
            return None
        scale = np.linalg.norm(affine[:, 0])
        if not (.84 <= scale <= 1.19) or np.linalg.norm(affine[:, 2]) > .23 * max(current.shape):
            return None
        return affine, source, target

    def predict_tracks(self, tracks, motion, dimensions):
        boxes = np.asarray([track.box for track in tracks]).reshape(-1, 4)
        if not len(boxes) or motion is None:
            return boxes
        affine, source, target = motion
        old_pixels = boxes * np.tile(dimensions, 2)
        old_lo, old_hi = old_pixels[:, :2], old_pixels[:, 2:]
        middle = (old_lo + old_hi) / 2
        shifted = middle @ affine[:, :2].T + affine[:, 2]
        if self.local_motion:
            flow_residual = target - (source @ affine[:, :2].T + affine[:, 2])
            for index, (point, width_height) in enumerate(zip(middle, old_hi - old_lo)):
                radius = max(12, float(np.linalg.norm(width_height) * 1.10))
                squared = ((source - point) ** 2).sum(1)
                nearby = np.flatnonzero(squared <= radius**2)
                if len(nearby) < 3:
                    continue
                nearest = nearby[np.argsort(squared[nearby])[:8]]
                correction = np.median(flow_residual[nearest], axis=0)
                deviations = np.linalg.norm(flow_residual[nearest] - correction, axis=1)
                if np.median(deviations) <= 2.8 and np.linalg.norm(correction) <= .06 * max(dimensions):
                    shifted[index] += correction
        half_size = (old_hi - old_lo) @ np.abs(affine[:, :2]).T / 2
        return np.column_stack((shifted - half_size, shifted + half_size)) / np.tile(dimensions, 2)

    @staticmethod
    def appearance(frame, boxes):
        height, width = frame.shape[:2]
        colors = []
        for box in boxes:
            lo, hi = box[:2], box[2:]
            inset = .22 * (hi - lo)
            left, top = ((lo + inset) * (width, height)).astype(int)
            right, bottom = np.ceil((hi - inset) * (width, height)).astype(int)
            patch = frame[max(0, top):min(height, bottom), max(0, left):min(width, right)]
            color = np.median(patch.reshape(-1, 3), axis=0) if patch.size else np.zeros(3)
            colors.append(color / max(1., float(color.sum())))
        return np.asarray(colors).reshape(-1, 3)

    def associate(self, predicted, fresh, colors, tracks, motion):
        if not tracks or not len(fresh):
            return {}
        intersection = (np.minimum(predicted[:, None, 2:], fresh[None, :, 2:])
                        - np.maximum(predicted[:, None, :2], fresh[None, :, :2])).clip(0).prod(2)
        old_size = (predicted[:, 2:] - predicted[:, :2]).clip(.00001)
        new_size = (fresh[:, 2:] - fresh[:, :2]).clip(.00001)
        old_area = old_size.prod(1)[:, None]
        new_area = new_size.prod(1)[None, :]
        iou = intersection / (old_area + new_area - intersection)
        old_centers = predicted[:, :2] + old_size / 2
        new_centers = fresh[:, :2] + new_size / 2
        distance = np.linalg.norm(old_centers[:, None] - new_centers[None, :], axis=2)
        distance /= np.maximum(.008, np.linalg.norm(old_size, axis=1)[:, None])
        ratio = new_area / old_area
        gaps = np.array([self.frame_index - track.last_seen - 1 for track in tracks])[:, None]
        chroma = np.asarray([track.chroma for track in tracks])
        color_diff = np.abs(chroma[:, None] - colors[None, :]).sum(2)
        gate = (.60 if motion is None else .85) + np.minimum(gaps, 3) * .055
        feasible = ((iou >= .13) | (distance <= gate)) & (ratio > .38) & (ratio < 2.6)
        # Older identities need image registration and reasonably similar fruit color.
        feasible &= (gaps <= 3) | ((motion is not None) & (color_diff < .23))
        cost = np.where(feasible, 1 - iou + .29 * distance + .60 * color_diff + .035 * gaps, 1e4)
        return {col: row for row, col in zip(*linear_sum_assignment(cost)) if feasible[row, col]}

    def update(self, detections, *, frame):
        self.frame_index += 1
        current = self.grayscale(frame)
        motion = self.camera_motion(self.previous, current)
        self.previous = current
        entries = [(key, track) for key, track in self.tracks.items()
                   if self.frame_index - track.last_seen <= self.max_gap]
        entries.sort(key=lambda entry: entry[0])
        tracks = [track for _, track in entries]
        predicted = self.predict_tracks(tracks, motion, np.array(current.shape[::-1]))
        fresh = np.asarray([d['box'] for d in detections]).reshape(-1, 4)
        appearance = self.appearance(frame, fresh)
        matches = self.associate(predicted, fresh, appearance, tracks, motion)
        self.tracks = dict(entries)
        for track, box in zip(tracks, predicted):
            track.box = box
        for index, detection in enumerate(detections):
            if index in matches:
                identifier, track = entries[matches[index]]
                if self.frame_index - track.last_seen > 3 and not track.counted:
                    track.observed = 0
                track.box = fresh[index]
                track.chroma = .75 * track.chroma + .25 * appearance[index]
                track.last_seen = self.frame_index
                track.observed += 1
            else:
                identifier = self.next_id
                self.next_id += 1
                track = FruitTrack(fresh[index], appearance[index], self.frame_index)
                self.tracks[identifier] = track
            if not track.counted and track.observed >= self.confirmation_hits:
                self.total += 1
                track.counted = True
            detection.update(id=identifier, confirmed=track.counted)
        return detections

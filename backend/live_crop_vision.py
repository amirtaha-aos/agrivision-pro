"""Frame-local measurements and per-viewer tracking for RGB streams."""
import math
import threading
from pathlib import Path

import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment

from live_foliage import foliage_candidates
from rgb_illumination import colour_evidence, exposure_corrected, exposure_gain
from apple_health_analyzer import AppleHealthAnalyzer

_MODEL_LOCK = threading.Lock()
_model = None
_surface = AppleHealthAnalyzer()


def apple_tiles(frame, detailed):
    h,w = frame.shape[:2]
    if not detailed or max(h,w)<950:
        return [(frame,0,0)]
    if w>=h:
        span = math.ceil(w*.56)
        return [(frame[:,:span],0,0),(frame[:,w-span:],w-span,0)]
    span = math.ceil(h*.56)
    return [(frame[:span,:],0,0),(frame[h-span:,:],0,h-span)]


def orchard_boxes(results, tiles, width, height):
    # Map each tile to source coordinates, omit edge fragments, merge duplicate detections.
    candidates, scores = [], []
    for result,(tile,dx,dy) in zip(results,tiles):
        h,w = tile.shape[:2]
        for x1,y1,x2,y2,score,category in result.boxes.data.cpu().numpy():
            if int(category)!=47:
                continue
            if (dx and x1<2) or (dy and y1<2) or (dx+w<width and x2>w-2) or (dy+h<height and y2>h-2):
                continue
            left,right = np.clip([int(x1)+dx,math.ceil(x2)+dx],0,width)
            top,bottom = np.clip([int(y1)+dy,math.ceil(y2)+dy],0,height)
            if right>left and bottom>top:
                candidates.append([int(left),int(top),int(right-left),int(bottom-top)])
                scores.append(float(score))
    if not candidates:
        return []
    kept = cv2.dnn.NMSBoxes(candidates,scores,0,.45)
    return [(candidates[i],scores[i]) for i in np.asarray(kept).reshape(-1)[:200]]


def apple_detections(frame, detailed=False):
    global _model
    from ultralytics import YOLO
    with _MODEL_LOCK:
        if _model is None:
            weights = Path(__file__).resolve().with_name('yolov8n.pt')
            if not weights.is_file():
                raise RuntimeError('Missing installed apple detector weights: yolov8n.pt')
            _model = YOLO(str(weights))
            if _model.names.get(47) != 'apple':
                _model = None
                raise RuntimeError('Installed weights do not provide the expected apple class')
        tiles = apple_tiles(frame,detailed)
        gain = exposure_gain(frame)
        inference_tiles = [exposure_corrected(tile, gain) for tile, _, _ in tiles]
        results = _model.predict(inference_tiles, imgsz=960, classes=[47], conf=.18,
                                 iou=.45,max_det=150,verbose=False,device='cpu')
        boxes = orchard_boxes(results, tiles,frame.shape[1],frame.shape[0])
    detections = []
    height, width = frame.shape[:2]
    for (x1,y1,bw,bh), confidence in boxes:
        x2,y2 = x1+bw,y1+bh
        status = apple_surface(frame[y1:y2, x1:x2])
        detections.append(dict(box=[float(x1/width), float(y1/height), float(x2/width), float(y2/height)],
                               confidence=round(float(confidence), 3), appearance=status))
    return detections


def orchard_fruit_detections(frame, version=1, *, detail=False):
    from apple_fruit_detector import orchard_detections

    height, width = frame.shape[:2]
    objects = []
    for box, score in orchard_detections(frame, version, detail=detail):
        x1, y1, x2, y2 = np.rint(box * (width, height, width, height)).astype(int)
        objects.append(dict(box=box.tolist(), confidence=round(score, 3),
                            appearance=apple_surface(frame[y1:y2, x1:x2])))
    return objects


def apple_surface(patch):
    # Only assess visible surface at native resolution; never upsample a tiny fruit for this test.
    if min(patch.shape[:2]) < 32:
        return 'insufficient_detail'
    mask = _surface._surface_mask(patch)
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    valid = gray[mask > 0]
    if len(valid) < 450 or np.median(valid) < 40 or np.median(valid) > 235:
        return 'insufficient_detail'
    if cv2.Laplacian(gray, cv2.CV_32F)[mask > 0].var() < 16:
        return 'insufficient_detail'
    # Look for compact, locally dark patches inside the fruit. Shadows can also trigger this cue.
    k = max(5, min(25, int(min(gray.shape)*.18))) | 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k,k))
    dark = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, kernel)
    inside = cv2.erode(mask, np.ones((3,3), np.uint8)) > 0
    candidates = ((dark > 25) & inside).astype(np.uint8)
    _, _, stats, _ = cv2.connectedComponentsWithStats(candidates)
    for x, y, w, h, area in stats[1:]:
        if .004*len(valid) <= area <= .15*len(valid) and min(w,h) >= 3 and area/(w*h) >= .38:
            return 'inspect_surface'
    return 'no_visible_spot'


def vegetation(frame):
    green, yellow, _, _, _ = colour_evidence(
        frame, exposure_gain(frame), green_sat=42, green_max=94, yellow_sat=45, yellow_value=35,
    )
    return green.astype(np.uint8)*255, yellow.astype(np.uint8)*255


def soy_candidates(green, yellow):
    # Distinct green crowns separated by soil only. Merged canopy cannot resolve individuals.
    h, w = green.shape
    if np.mean(green > 0) > .78:
        return []
    k = max(3, round(min(h,w)/150)) | 1
    smooth = cv2.morphologyEx(green, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(k,k)))
    contours, _ = cv2.findContours(smooth, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    detections = []
    for contour in sorted(contours, key=cv2.contourArea, reverse=True):
        x,y,bw,bh = cv2.boundingRect(contour)
        area = cv2.contourArea(contour)
        if not (.001*h*w <= area <= .09*h*w and .4 < bw/bh < 2.6 and area/(bw*bh) > .28):
            continue
        if x==0 or y==0 or x+bw>=w or y+bh>=h:
            continue
        cut = np.zeros((bh,bw), np.uint8)
        cv2.drawContours(cut, [contour], -1, 255, -1, offset=(-x,-y))
        proportion = np.count_nonzero((yellow[y:y+bh,x:x+bw]>0) & (cut>0))/max(1,np.count_nonzero(cut))
        detections.append(dict(box=[x/w,y/h,(x+bw)/w,(y+bh)/h], confidence=None,
                               appearance='inspect_yellow' if proportion >= .12 else 'green_region'))
        if len(detections) >= 100:
            break
    return detections


class TrackCounter:
    """Count a track once after two consecutive observations. Keep brief occlusions alive."""
    def __init__(self):
        self.tracks = {}
        self.next_id = 1
        self.total = 0

    def skip_frame(self):
        # A rejected frame provides no evidence that a tracked object left the view.
        for track in self.tracks.values():
            track['streak'] = 0
            track['velocity'].fill(0)

    def update(self, detections, *, frame=None):
        previous = list(self.tracks.items())
        matches = {}
        if previous and detections:
            old = np.asarray([t['box'] + t['velocity']*(t['misses']+1) for _, t in previous])
            new = np.asarray([d['box'] for d in detections])
            low = np.maximum(old[:,None,:2], new[None,:,:2])
            high = np.minimum(old[:,None,2:], new[None,:,2:])
            intersection = np.maximum(0,high-low).prod(2)
            old_size = np.maximum(.00001,old[:,2:]-old[:,:2])
            new_size = np.maximum(.00001,new[:,2:]-new[:,:2])
            union = old_size.prod(1)[:,None]+new_size.prod(1)[None,:]-intersection
            iou = intersection/np.maximum(1e-9,union)
            distances = np.linalg.norm((old[:,:2]+old_size/2)[:,None,:]-(new[:,:2]+new_size/2)[None,:,:],axis=2)
            distances /= np.maximum(.008,np.linalg.norm(old_size,axis=1)[:,None])
            ratio = new_size.prod(1)[None,:]/old_size.prod(1)[:,None]
            feasible = ((iou>=.12)|(distances<=.65)) & (ratio>.38) & (ratio<2.65)
            costs = np.where(feasible, 1-iou+.30*distances, 1e4)
            for row,col in zip(*linear_sum_assignment(costs)):
                if feasible[row,col]:
                    matches[col] = previous[row][0]
        for track in self.tracks.values():
            track['misses'] += 1
        for index, detection in enumerate(detections):
            box = np.asarray(detection['box'])
            track_id = matches.get(index)
            if track_id is None:
                track_id = self.next_id
                self.next_id += 1
                track = self.tracks[track_id] = dict(box=box, velocity=np.zeros(4), misses=0, streak=0, counted=False)
            else:
                track = self.tracks[track_id]
                track['velocity'] = .5*track['velocity'] + .5*(box-track['box'])/track['misses']
                if track['misses'] > 1:
                    track['streak'] = 0
            track.update(box=box, misses=0, streak=track['streak']+1)
            if track['streak'] >= 2 and not track['counted']:
                track['counted'] = True
                self.total += 1
            detection.update(id=track_id, confirmed=track['counted'])
        self.tracks = {key:t for key,t in self.tracks.items() if t['misses']<=4}
        return detections


def inspect_frame(frame, crop, view, tracks, detailed=False, aerial_confirmed=False, *, usable=True, detector="legacy", still=False):
    if view == 'seedling' and crop == 'soybean':
        mode = 'soy_seedlings'
    elif view == 'plant' and crop in ('apple', 'soybean'):
        mode = 'tree_crowns' if crop == 'apple' else 'soy_plants'
    elif crop == 'apple':
        mode = 'apple'
    else:
        mode = 'soy_regions' if crop == 'soybean' and view != 'harvest' else 'field_rgb'

    if mode == 'soy_seedlings' and (not aerial_confirmed or min(frame.shape[:2]) < 256):
        tracks.skip_frame()
        return dict(research_prediction=None, mode=mode, objects=[], visible=None,
                    total=None, metrics=None, seedling_view_required=True)

    if not usable:
        tracks.skip_frame()
        return dict(research_prediction=None, mode=mode, objects=[], visible=None,
                    total=tracks.total if not still and mode != 'field_rgb' else None, metrics=None)

    metrics = None
    if mode == 'soy_seedlings' and detector == 'soy-seedlings':
        from soybean_seedling_detector import detect_seedlings
        objects = detect_seedlings(frame)
    elif mode in ('tree_crowns', 'soy_plants', 'soy_seedlings'):
        objects = foliage_candidates(frame, mode == 'tree_crowns')
    elif mode == 'apple':
        if detector == 'orchard-v2':
            objects = orchard_fruit_detections(frame, 2, detail=detailed)
        elif detector == 'orchard':
            objects = orchard_fruit_detections(frame, detail=detailed)
        else:
            objects = apple_detections(frame, detailed)
    else:
        green, yellow = vegetation(frame)
        metrics = dict(green=round(float(np.mean(green>0))*100,1), yellow=round(float(np.mean(yellow>0))*100,1))
        objects = soy_candidates(green,yellow) if mode == 'soy_regions' else []
    prediction = None
    if view == 'plant' and crop in ('apple', 'soybean'):
        if crop == 'soybean' and aerial_confirmed:
            from field_model import classify_frame
            prediction = classify_frame(frame, 'soybean_uav')
        else:
            prediction = dict(status='outside_training_domain', field_validated=False)
    elif view == 'harvest':
        prediction = dict(status='outside_training_domain', field_validated=False)
    if still:
        objects = [dict(obj, id=identifier, confirmed=False) for identifier, obj in enumerate(objects, 1)]
    else:
        objects = tracks.update(objects, frame=frame)
    return dict(research_prediction=prediction, mode=mode, objects=objects,
                visible=len(objects) if mode != 'field_rgb' else None,
                total=tracks.total if not still and mode != 'field_rgb' else None, metrics=metrics)

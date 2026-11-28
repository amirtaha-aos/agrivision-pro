"""Locate candidate crowns in RGB crop views and describe their visible foliage."""
import cv2
import numpy as np
from scipy.ndimage import find_objects
from scipy.spatial import cKDTree
from rgb_illumination import colour_evidence, exposure_corrected, exposure_gain


def foliage_candidates(frame, tree, gain=None):
    h, w = frame.shape[:2]
    scale = min(1, 800 / max(h, w))
    work = cv2.resize(frame, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    h, w = work.shape[:2]
    gain = exposure_gain(work) if gain is None else gain
    green, yellow, _, _, _ = colour_evidence(
        work, gain, green_sat=38, green_max=94, yellow_sat=52, yellow_hue=(21,30), yellow_value=50,
    )
    green = green.astype(np.uint8)*255
    yellow = yellow.astype(np.uint8)*255
    brightness = work.max(axis=2)
    gray = cv2.cvtColor(exposure_corrected(work, gain), cv2.COLOR_BGR2GRAY)
    edges = cv2.Laplacian(gray, cv2.CV_32F)
    # Smooth grass paths between orchard rows are a poor tree seed.
    seed_green = green.copy()
    if tree:
        texture = cv2.absdiff(gray, cv2.GaussianBlur(gray, (0, 0), 2))
        textured = cv2.blur(texture, (9, 9)) > 6
        seed_green[~textured] = 0
    radius = max(2, round(min(h, w) * (.009 if tree else .014)))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2*radius+1, 2*radius+1))
    # Include yellow foliage near green leaves without seeding plants on bare soil.
    support = seed_green | (yellow & cv2.dilate(seed_green, kernel, iterations=5))
    support = cv2.morphologyEx(support, cv2.MORPH_CLOSE, kernel)
    support = cv2.morphologyEx(support, cv2.MORPH_OPEN, kernel)
    if np.mean(support > 0) > .9:
        return []
    dist = cv2.distanceTransform(support, cv2.DIST_L2, 5)
    dist = cv2.GaussianBlur(dist, (0, 0), max(1, radius/2))
    spacing = max(9, round(min(h, w) * (.075 if tree else .14))) | 1
    peaks = (dist == cv2.dilate(dist, np.ones((spacing, spacing), np.uint8))) & (dist >= radius*1.65)
    count, _, _, centres = cv2.connectedComponentsWithStats(peaks.astype(np.uint8))
    if count < 2:
        return []
    # Split touching foliage at the nearest local thickness peak within its own island.
    _, islands = cv2.connectedComponents(support)
    centres = np.rint(centres[1:]).astype(int)
    centre_groups = islands[centres[:, 1], centres[:, 0]]
    labels = np.zeros_like(islands)
    next_label = 1
    for island, bounds in enumerate(find_objects(islands), 1):
        local_centres = centres[centre_groups == island]
        if bounds is None or len(local_centres) == 0:
            continue
        rows, cols = np.nonzero(islands[bounds] == island)
        coords = np.column_stack((cols + bounds[1].start, rows + bounds[0].start))
        _, nearest = cKDTree(local_centres).query(coords)
        # Limit the inferred crown footprint in continuous rows with no visible boundary.
        centres_for_pixels = local_centres[nearest]
        widths = dist[centres_for_pixels[:, 1], centres_for_pixels[:, 0]]
        near_peak = np.sum((coords - centres_for_pixels)**2, axis=1) <= (1.55 * widths)**2
        labels[bounds][rows[near_peak], cols[near_peak]] = nearest[near_peak] + next_label
        next_label += len(local_centres)
    objects = []
    for label, region in enumerate(find_objects(labels), 1):
        if region is None:
            continue
        ys, xs = region
        bw, bh = xs.stop-xs.start, ys.stop-ys.start
        if min(bw, bh) < 3*radius or not .28 < bw/bh < 3.5:
            continue
        mask = labels[region] == label
        if not .0006*h*w < mask.sum() < .22*h*w or mask.mean() < .32:
            continue
        green_pixels = mask & (green[region] > 0)
        yellow_pixels = mask & (yellow[region] > 0)
        foliage = green_pixels | yellow_pixels
        if foliage.sum() < .27 * mask.sum():
            continue
        interior = cv2.erode(foliage.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        quality = (interior.sum() >= 60 and edges[region][interior].var() >= 12
                   and min(bw, bh) >= 18 and foliage.sum() >= 180
                   and np.median(brightness[region][foliage]) >= max(30, 48/gain)
                   and np.percentile(gray[region][foliage], 90) - np.percentile(gray[region][foliage], 10) >= 10)
        percent = round(100 * yellow_pixels.sum() / foliage.sum(), 1) if quality else None
        appearance = 'insufficient_detail' if percent is None else 'inspect_yellow' if percent >= 18 else 'mostly_green'
        objects.append(dict(box=[xs.start/w, ys.start/h, xs.stop/w, ys.stop/h],
                            confidence=None, appearance=appearance, yellow_percent=percent))
    return sorted(objects, key=lambda obj: (obj['box'][2]-obj['box'][0])*(obj['box'][3]-obj['box'][1]), reverse=True)[:120]

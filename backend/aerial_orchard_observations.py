"""Image-space orchard scouting observations that do not load a calibration model."""

from live_foliage import foliage_candidates
from rgb_illumination import capture_quality


AERIAL_METHOD = "rgb_canopy_candidates"


def orchard_observations(frame):
    quality = capture_quality(frame)
    candidates = [] if quality["issues"] else foliage_candidates(frame, tree=True)
    return {
        "method": AERIAL_METHOD,
        "status": "review_candidates" if candidates else "insufficient_detail",
        "image_quality": quality,
        "field_validated": False,
        "georeferenced": False,
        "visible_candidates": len(candidates),
        "candidates": candidates,
        "diagnosis": None,
    }

"""Extract visible crown candidates from a north-up, WGS84 RGB orthomosaic."""
from pathlib import Path
import cv2
import numpy as np
from pydantic import BaseModel, Field, ConfigDict
from shapely.geometry import Point, Polygon, box

from field_reporting import FieldReportRequest, Observation, REVIEW_THRESHOLD, field_report
from live_foliage import foliage_candidates
from rgb_illumination import RGB_METHOD, exposure_gain
from survey_geometry import _latlon_to_local


class ImageBounds(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    west: float = Field(ge=-180, le=180)
    south: float = Field(ge=-80, le=80)
    east: float = Field(ge=-180, le=180)
    north: float = Field(ge=-80, le=80)


YELLOW_REVIEW_PERCENT = 18


def report_from_orthomosaic(frame, filename, crop, bounds, request, *, source_sha256=None):
    if not bounds.west < bounds.east or not bounds.south < bounds.north:
        raise ValueError('The north-up image bounds are reversed')
    boundary = Polygon([(p.lon, p.lat) for p in request.boundary])
    if not boundary.is_valid:
        raise ValueError('Invalid confirmed farm boundary')

    origin = (request.boundary[0].lat, request.boundary[0].lon)
    southwest = _latlon_to_local(bounds.south, bounds.west, *origin)
    northeast = _latlon_to_local(bounds.north, bounds.east, *origin)
    footprint = box(*southwest, *northeast)
    if boundary.intersection(box(bounds.west,bounds.south,bounds.east,bounds.north)).area == 0:
        raise ValueError('Orthomosaic does not overlap the confirmed farm')

    h, w = frame.shape[:2]
    candidates = []
    gain = exposure_gain(frame)
    stride, padding = 600, 100
    for top in range(0, h, stride):
        for left in range(0, w, stride):
            x0, y0 = max(left-padding, 0), max(top-padding, 0)
            x1, y1 = min(left+stride+padding, w), min(top+stride+padding, h)
            detected = foliage_candidates(frame[y0:y1,x0:x1], tree=crop=='apple', gain=gain)
            for item in detected:
                a,b,c,d = item['box']
                x = x0+(a+c)*(x1-x0)/2
                y = y0+(b+d)*(y1-y0)/2
                if left <= x < left+stride and top <= y < top+stride:
                    candidates.append(([x0+a*(x1-x0),y0+b*(y1-y0),
                                        (c-a)*(x1-x0),(d-b)*(y1-y0)],item))
    observations = []
    visible_yellow = {}
    inside_candidates = 0
    if candidates:
        boxes = [bbox for bbox,_ in candidates]
        keep = cv2.dnn.NMSBoxes(boxes,[1.0]*len(boxes),0,.3)
        for idx in np.asarray(keep).reshape(-1):
            bbox,item = candidates[int(idx)]
            x,y,bw,bh = bbox
            lon = bounds.west + ((x+bw/2)/w)*(bounds.east-bounds.west)
            lat = bounds.north - ((y+bh/2)/h)*(bounds.north-bounds.south)
            if not boundary.covers(Point(lon,lat)):
                continue
            inside_candidates += 1
            if item['yellow_percent'] is not None:
                # Visible yellowing is an engineering threshold for ground review.
                identity = f'crown-{idx+1}'
                yellow = float(item['yellow_percent'])
                visible_yellow[identity] = yellow
                concern = min(1., REVIEW_THRESHOLD * (yellow / YELLOW_REVIEW_PERCENT))
                observations.append(Observation(plant_id=identity, lat=lat, lon=lon,
                                                concern=concern, source_image=Path(filename).name,
                                                location_method='orthomosaic'))
    request = FieldReportRequest.model_validate(dict(request.model_dump(), observations=observations))
    source = {
        'type': 'rgb_orthomosaic',
        'signal': 'visible_foliage_yellowing',
        'identity_scope': 'candidate_regions',
        'crop': crop,
        'image': Path(filename).name,
        'sha256': source_sha256,
        'bounds': bounds.model_dump(),
        'review_yellow_percent': YELLOW_REVIEW_PERCENT,
        'rgb_method': RGB_METHOD,
        'exposure_gain': round(gain, 3),
        'footprint_basis': 'supplied_rectangular_bounds',
    }
    report = field_report(request, footprint=footprint, source=source)
    visits = report['scouting_points']['features']
    for feature in visits:
        properties = feature['properties']
        properties['visible_yellow_percent'] = visible_yellow[properties['observation_id']]
    visits.sort(key=lambda feature: (
        -feature['properties']['visible_yellow_percent'],
        feature['properties']['observation_id'],
    ))
    report['assessable_candidates'] = len(observations)
    report['source_limitations'] = 'Raster must be north-up and rectified with verified WGS84 bounds. The footprint is the supplied rectangle; internal no-data holes are not verified.'
    report['limitations'].append('Count is a crown estimate. Overlapping plants can merge, and a single crown can split. Map colours represent measured yellow foliage; they do not identify disease.')
    report['measurement'] = 'visible_foliage_yellowing'
    report['candidate_regions_inside_boundary'] = inside_candidates
    report['unassessable_candidates'] = inside_candidates - len(observations)
    return report

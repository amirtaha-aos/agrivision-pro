"""Spatial reporting from explicit, georeferenced field observations."""
import math
from typing import Annotated, Literal
import numpy as np
from pydantic import BaseModel, Field, ConfigDict, StringConstraints
from scipy.stats import t
from scipy.spatial import cKDTree
from shapely import prepare
from shapely.geometry import Polygon, Point, box
from survey_operations import GPS
from survey_geometry import _latlon_to_local, _local_to_latlon


REVIEW_THRESHOLD = .65


class Observation(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra='forbid')
    plant_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    lat: float = Field(ge=-80,le=80)
    lon: float = Field(ge=-180,le=180)
    concern: float = Field(ge=0,le=1)
    source_image: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    location_method: Literal['surveyed','orthomosaic','calibrated_projection']


class FieldReportRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra='forbid')
    boundary: list[GPS] = Field(min_length=3,max_length=80)
    observations: list[Observation] = Field(default_factory=list,max_length=10000)
    radius_m: float = Field(default=15,ge=1,le=100)
    grid_m: float = Field(default=5,ge=1,le=50)
    # Ground-measured, representative yield samples per unit area.
    yield_samples_kg_m2: list[float] = Field(default_factory=list,max_length=1000)
    representative_sampling_confirmed: bool = False


def field_report(request, footprint=None, *, source=None):
    source = source or {
        'type': 'imported_observations',
        'signal': 'reported_concern',
        'identity_scope': 'submitted_plant_ids',
    }
    origin = (request.boundary[0].lat,request.boundary[0].lon)
    polygon = Polygon([_latlon_to_local(p.lat,p.lon,*origin) for p in request.boundary])
    if not polygon.is_valid or polygon.area<25:
        raise ValueError('Invalid farm boundary')
    prepare(polygon)
    grouped = {}
    for o in request.observations:
        xy = _latlon_to_local(o.lat,o.lon,*origin)
        if not polygon.covers(Point(xy)):
            raise ValueError('Observation outside farm: '+o.plant_id)
        group = grouped.setdefault(o.plant_id,[])
        if group and math.dist(xy,group[0][0])>3:
            raise ValueError('Conflicting locations for plant '+o.plant_id)
        group.append((xy,o))
    plants = []
    priority_observations = {}
    for identity,entries in grouped.items():
        xy = entries[0][0] if len(entries) == 1 else np.mean([v[0] for v in entries], axis=0)
        # Use the highest observed concern to avoid averaging away a visible symptom.
        observation = min(
            (entry[1] for entry in entries),
            key=lambda item: (-item.concern, item.source_image, item.lat, item.lon, item.location_method),
        )
        priority_observations[identity] = observation
        concern = observation.concern
        lat,lon = _local_to_latlon(*xy,*origin)
        plants.append(dict(id=identity,lat=lat,lon=lon,concern=concern,xy=list(xy),
                           evidence=sorted(set(v[1].source_image for v in entries)),
                           location_methods=sorted(set(v[1].location_method for v in entries))))
    xy = np.array([p['xy'] for p in plants]).reshape(-1,2);scores=np.array([p['concern'] for p in plants])
    index = cKDTree(xy) if len(xy) else None
    x0,y0,x1,y1 = polygon.bounds
    if math.ceil((x1-x0)/request.grid_m)*math.ceil((y1-y0)/request.grid_m)>10000:
        raise ValueError('Choose a larger grid cell size; maximum 10000 cells')
    features=[];supported_area=0
    coverage = footprint.buffer(.001) if footprint is not None else None
    for x in np.arange(x0,x1,request.grid_m):
        for y in np.arange(y0,y1,request.grid_m):
            cell=box(x,y,x+request.grid_m,y+request.grid_m).intersection(polygon)
            if cell.is_empty or cell.area==0:
                continue
            concern = None
            nearby_count = 0
            if index is not None and (coverage is None or coverage.covers(cell)):
                centre = cell.representative_point()
                point = (centre.x, centre.y)
                # Retain input order so the weighted reduction stays reproducible.
                near = index.query_ball_point(point, request.radius_m, return_sorted=True)
                nearby_count = len(near)
                if nearby_count >= 2 or (nearby_count == 1 and cell.covers(Point(xy[near[0]]))):
                    distance = np.linalg.norm(xy[near] - point, axis=1)
                    weights = 1 / np.maximum(distance, 1)**2
                    concern = float(np.average(scores[near], weights=weights))
                    supported_area += cell.area
            # Convert clipped rings, including concave multi-polygons, to geographic GeoJSON.
            def ring(coords):
                return [[lon,lat] for lat,lon in [_local_to_latlon(a,b,*origin) for a,b in coords]]
            polygons=[cell] if cell.geom_type=='Polygon' else list(cell.geoms)
            coords=[[ring(p.exterior.coords)]+[ring(h.coords) for h in p.interiors] for p in polygons if p.geom_type=='Polygon']
            geometry=dict(type='MultiPolygon',coordinates=coords)
            features.append(dict(type='Feature',geometry=geometry,properties=dict(concern=concern,
                support_count=nearby_count if concern is not None else 0,status='no_data' if concern is None else 'review' if concern>=REVIEW_THRESHOLD else 'watch' if concern>=.3 else 'low_observed_concern')))
    yield_estimate=None
    samples=np.array(request.yield_samples_kg_m2,dtype=float)
    if len(samples) and (not np.isfinite(samples).all() or np.any(samples<0)):
        raise ValueError('Yield samples must be finite, nonnegative kg/m²')
    if request.representative_sampling_confirmed and len(samples)>=5:
        mean=float(samples.mean()); margin=float(t.ppf(.975,len(samples)-1)*samples.std(ddof=1)/math.sqrt(len(samples)))
        yield_estimate=dict(total_kg=mean*polygon.area,interval_95_kg=[max(0,mean-margin)*polygon.area,(mean+margin)*polygon.area],
                            samples=len(samples),method='Student-t interval from representative ground yield samples',
                            limitation='Sampling interval excludes seasonal weather, management and measurement biases.')
    supported_percent = 100 * supported_area / polygon.area
    review_plants = sorted(
        (plant for plant in plants if plant['concern'] >= REVIEW_THRESHOLD),
        key=lambda plant: (-plant['concern'], plant['id']),
    )
    provenance = {
        'source': source,
        'boundary': [point.model_dump() for point in request.boundary],
        'review_threshold': REVIEW_THRESHOLD,
        'evidence_supported_area_percent': supported_percent,
        'no_data_area_percent': max(0., 100 - supported_percent),
        'interpolation': {'grid_m': request.grid_m, 'radius_m': request.radius_m},
        'ground_verification': 'required',
    }
    scouting_features = []
    for plant in review_plants:
        observation = priority_observations[plant['id']]
        scouting_features.append({
            'type': 'Feature',
            'geometry': {'type': 'Point', 'coordinates': [observation.lon, observation.lat]},
            'properties': {
                'observation_id': plant['id'],
                'priority_score': observation.concern,
                'reason': source['signal'],
                'source_images': [observation.source_image],
                'location_methods': [observation.location_method],
                'ground_verification': 'required',
            },
        })
    return dict(boundary=provenance['boundary'], observed_unique_plants=len(plants), plants_needing_review=len(review_plants),
                area_ha=polygon.area/10000, supported_area_percent=supported_percent,
                yield_estimate=yield_estimate, plants=plants, source=source,
                contour=dict(type='FeatureCollection',features=features,provenance=provenance),
                scouting_points=dict(type='FeatureCollection',features=scouting_features,provenance=provenance),
                limitations=['Counts describe georeferenced observations. Hidden or unobserved plants are excluded.',
                             'Contour colours interpolate recorded concern within the configured radius.',
                             'Pre-harvest yield forecasting needs crop-stage and calibrated historical/ground measurements.'])

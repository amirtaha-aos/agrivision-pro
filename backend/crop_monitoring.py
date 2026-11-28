"""Stage-aware monitoring. RGB measurements are proxies, never calibrated yield/disease scores."""
from datetime import date, timedelta
import hashlib
from typing import Literal, Optional, List

import cv2
import numpy as np
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from rgb_illumination import RGB_METHOD, capture_quality, colour_evidence, exposure_gain
from solar_geometry import solar_position

SOURCES = {
    'apple_load': 'https://cce.cornell.edu/lake-ontario-fruit-program/horticulture/precision-apple-cropload-management',
    'apple_maturity': 'https://extension.psu.edu/fruit-harvest-determining-apple-fruit-maturity-and-optimal-harvest-date',
    'soy_stages': 'https://extension.umn.edu/agriculture/crop-production/soybean/soybean-growth-stages',
    'soy_yield': 'https://ag.purdue.edu/news/department/agry/soybean-news/archive/estimating-soybean-yields.html',
    'soy_water': 'https://extensionpubs.unl.edu/publication/g1367/na/html/view',
    'canada_soy_scouting': 'https://www.manitoba.ca/agriculture/crops/insects/soybean-aphids.html',
    'ontario_scouting': 'https://www.ontario.ca/files/2022-10/omafra-agronomy-guide-for-field-crops-en-2022-10-13.pdf',
}
# Cadences are editable engineering defaults for repeated scouting, not validated thresholds.
STAGES = {
    'apple': [
        ('dormant', 'Dormant buds / جوانه‌های خواب', 14, 'Bud load and pruning baseline', ['bud count', 'tree density', 'cultivar']),
        ('bloom', 'Bloom / گل‌دهی', 3, 'Bloom density and fruit-set baseline', ['flower clusters', 'pollination', 'frost observations']),
        ('fruit_set', 'Fruit set / تشکیل میوه', 3, 'Fruit retention and crop load', ['fruitlets per tree', 'fruitlet growth', 'drop']),
        ('fruit_growth', 'Fruit growth / رشد میوه', 7, 'Fruit size, canopy changes and retained load', ['fruit count per tree', 'fruit diameter with scale', 'soil moisture']),
        ('preharvest', 'Preharvest / پیش از برداشت', 7, 'Maturity sampling, starting 4–5 weeks before expected harvest', ['starch index and scale', 'firmness', 'Brix', 'cultivar', 'fruit mass']),
        ('harvest', 'Harvest / برداشت', 3, 'Verify maturity and weigh actual harvest', ['actual kg per block', 'marketable fraction', 'maturity tests']),
    ],
    'soybean': [
        ('VE_VC', 'VE–VC / سبزشدن', 7, 'Stand establishment and gaps', ['plants per square metre', 'emergence uniformity']),
        ('V', 'Vegetative / رشد رویشی', 7, 'Canopy cover and stand uniformity', ['node count', 'stand density', 'soil moisture']),
        ('R1_R2', 'R1–R2 / گل‌دهی', 5, 'Confirm flowering by ground inspection', ['open flowers and node position', 'canopy cover']),
        ('R3_R4', 'R3–R4 / تشکیل غلاف', 3, 'Critical pod-development monitoring', ['pod number and size', 'soil moisture', 'canopy changes']),
        ('R5', 'R5 / شروع پرشدن دانه', 3, 'Early yield scenarios; large remaining uncertainty', ['pods per plant', 'seeds per pod', 'expected mature seed mass', 'stand density']),
        ('R6', 'R6 / دانه کامل', 3, 'Repeat representative yield sampling', ['filled pods', 'seeds per pod', 'mature seed mass scenario', 'soil moisture']),
        ('R7_R8', 'R7–R8 / رسیدگی', 3, 'Separate normal senescence from stress; verify seed moisture', ['mature pod proportion', 'measured grain moisture', 'harvest losses']),
    ],
}

class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False, str_strip_whitespace=True)

class YieldSample(StrictModel):
    """One independently sampled zone. Mass values must refer to expected mature product."""
    zone: str = Field(min_length=1, max_length=120)
    density_per_ha: float = Field(gt=0, le=2000000)
    sampled_units: int = Field(ge=1, le=100000)
    organs_count: int = Field(ge=0, le=10000000)
    mature_mass_g_low: float = Field(gt=0, le=2000)
    mature_mass_g_high: float = Field(gt=0, le=2000)
    seeds_per_pod: Optional[float] = Field(default=None, gt=0, le=5)
    retention_low: float = Field(default=1, ge=0, le=1)
    retention_high: float = Field(default=1, ge=0, le=1)

    @model_validator(mode='after')
    def check_ranges(self):
        if self.mature_mass_g_low > self.mature_mass_g_high or self.retention_low > self.retention_high:
            raise ValueError('Low scenario values must not exceed high values')
        return self

class FrameLocation(StrictModel):
    frame_index: int = Field(ge=0)
    capture_id: str = Field(min_length=1, max_length=160)
    captured_at: AwareDatetime
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    altitude_wgs84_m: Optional[float] = Field(default=None, ge=-500, le=12000)
    horizontal_accuracy_m: float = Field(gt=0, le=1000)

class MonitoringContext(StrictModel):
    crop: Literal['apple', 'soybean']
    stage: str = 'unknown'
    view: Literal['aerial', 'canopy', 'closeup'] = 'aerial'
    cultivar: str = Field(default='', max_length=120)
    country: str = Field(default='CA', min_length=2, max_length=2)
    province: str = Field(default='', max_length=120)
    field_id: str = Field(default='unassigned', min_length=1, max_length=120)
    mission_id: str = Field(default='unassigned', min_length=1, max_length=120)
    drone_id: str = Field(default='unassigned', min_length=1, max_length=120)
    plot_id: str = Field(default='', max_length=120)
    acquisition_profile: str = Field(default='', max_length=120)
    frame_locations: List[FrameLocation] = Field(default_factory=list, max_length=10000)
    # Public demonstration footage may have no verified recording date.
    observed_on: Optional[date] = None
    expected_harvest: Optional[date] = None
    repeat_days: Optional[int] = Field(default=None, ge=1, le=30)
    # Normalized [left, top, right, bottom]; same ROI is applied to each video frame.
    roi: Optional[List[float]] = Field(default=None, min_length=4, max_length=4)
    yield_samples: List[YieldSample] = Field(default_factory=list, max_length=100)

    @model_validator(mode='after')
    def check_context(self):
        if self.stage not in ['unknown'] + [s[0] for s in STAGES[self.crop]]:
            raise ValueError('Growth stage does not belong to the selected crop')
        if self.expected_harvest and self.observed_on and self.expected_harvest < self.observed_on:
            raise ValueError('Expected harvest must be on or after observation date')
        if self.roi is not None:
            x1, y1, x2, y2 = self.roi
            if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
                raise ValueError('ROI must satisfy 0 <= left < right <= 1 and 0 <= top < bottom <= 1')
        if len({s.zone for s in self.yield_samples}) != len(self.yield_samples):
            raise ValueError('Use unique zone names; do not duplicate samples')
        if len({s.frame_index for s in self.frame_locations}) != len(self.frame_locations) or len({s.capture_id for s in self.frame_locations}) != len(self.frame_locations):
            raise ValueError('Frame indices and capture IDs must be unique within a recording')
        if self.crop == 'soybean' and any(s.seeds_per_pod is None for s in self.yield_samples):
            raise ValueError('Soybean samples require measured seeds_per_pod')
        if self.crop == 'apple' and any(s.seeds_per_pod is not None for s in self.yield_samples):
            raise ValueError('Apple samples must not include seeds_per_pod')
        return self

def monitoring_plan(ctx):
    windows = [dict(stage=s[0], label=s[1], default_repeat_days=s[2], purpose=s[3], measurements=s[4]) for s in STAGES[ctx.crop]]
    current = next((w for w in windows if w['stage'] == ctx.stage), None)
    interval = ctx.repeat_days or (current['default_repeat_days'] if current else 7)
    return {
        'stage_source': 'operator_supplied' if current else 'unknown',
        'current': current,
        'windows': windows,
        'repeat_days': interval,
        'next_observation': str(ctx.observed_on + timedelta(days=interval)) if ctx.observed_on else None,
        'date_status': 'operator_supplied' if ctx.observed_on else 'unknown_no_calendar_schedule',
        'cadence_basis': 'Configurable scouting default, not a locally validated agronomic threshold.',
        'apple_maturity_sampling_start': str(ctx.expected_harvest - timedelta(days=35)) if ctx.crop == 'apple' and ctx.expected_harvest else None,
        'acquisition': [
            'Repeat the same route, height, camera angle and exposure; prefer stable diffuse illumination and low wind.',
            'Collect close ground views in addition to aerial canopy views. RGB cannot observe hidden fruit or pods.',
            'Do not infer a growth stage, disease, Brix, firmness, NDVI or seed moisture from canopy colour alone.',
        ],
        'sources': SOURCES,
        'pest_scouting': {
            'detection_status': 'ground_confirmation_required',
            'focus': (['soybean aphid', 'defoliation', 'pod damage'] if ctx.crop == 'soybean' else ['apple scab symptoms', 'insect fruit injury', 'trap counts']),
            'canada_guidance': ('For Ontario soybean aphids: inspect 20–30 random interior plants, revisit every 7–10 days and every 3–4 days near concern; at least two visits establish a rising population.' if ctx.country == 'CA' and ctx.crop == 'soybean' else 'Use province-specific scouting, trap observations and local weather records.'),
            'required_evidence': ['close views of both leaf surfaces', 'ground counts and repeat visit', 'rain, leaf wetness and temperature history'],
            'action': 'Use aerial colour patterns to prioritize ground inspection. No pest identity or pesticide instruction is inferred from RGB colour.',
        },
    }

def yield_scenarios(ctx):
    allowed = {'apple': {'fruit_growth', 'preharvest', 'harvest'}, 'soybean': {'R5', 'R6', 'R7_R8'}}
    empty = dict(status='insufficient_evidence', calibrated=False, kg_per_ha=None, zones=[],
                 reason='Provide representative measured samples and a suitable growth stage; RGB alone is insufficient.')
    if ctx.stage not in allowed[ctx.crop] or not ctx.yield_samples:
        return empty
    zones = []
    for sample in ctx.yield_samples:
        organs_per_unit = sample.organs_count / sample.sampled_units
        multiplier = sample.seeds_per_pod if ctx.crop == 'soybean' else 1
        basis = sample.density_per_ha * organs_per_unit * multiplier / 1000
        zones.append(dict(zone=sample.zone, low_kg_per_ha=round(basis * sample.mature_mass_g_low * sample.retention_low, 2),
                          high_kg_per_ha=round(basis * sample.mature_mass_g_high * sample.retention_high, 2)))
    return dict(status='measured_input_scenarios', calibrated=False, kg_per_ha=None, zones=zones,
                reason='Scenario ranges, NOT confidence intervals or image-derived forecasts. No whole-field average without zone areas. Mass and density sampling errors are not quantified.',
                formula='density_per_ha × organs_count / sampled_units × seeds_per_pod (soybean only) × mature_mass_g / 1000 × retention')

def analyze_frame(frame, ctx):
    if frame is None or frame.dtype != np.uint8 or frame.ndim != 3 or frame.shape[2] != 3:
        raise ValueError('Expected a BGR uint8 image')
    # Identical decoded frames retain an identity across drone/report imports.
    digest = hashlib.sha256(str(frame.shape).encode() + frame.tobytes()).hexdigest()
    h, w = frame.shape[:2]
    if ctx.roi:
        x1, y1, x2, y2 = ctx.roi
        frame = frame[int(y1*h):int(y2*h), int(x1*w):int(x2*w)]
    if min(frame.shape[:2]) < 64:
        raise ValueError('Image/ROI must be at least 64 pixels on each side')
    scale = min(1., 1280 / max(frame.shape[:2]))
    if scale < 1:
        frame = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    gain = exposure_gain(frame)
    green, yellow, light_support, saturation, exg = colour_evidence(frame, gain)
    quality = capture_quality(frame, gain)
    usable = not quality['issues']
    valid = light_support & (saturation >= 35)
    # Fractions are of the entire ROI, never falsely called disease prevalence.
    metrics = None
    if usable:
        metrics = dict(green_pixel_pct=round(float(np.mean(green)*100), 2),
                       yellow_pixel_pct=round(float(np.mean(yellow)*100), 2),
                       valid_colour_pct=round(float(np.mean(valid)*100), 2),
                       normalized_excess_green=round(float(np.mean(exg)), 4))
    overlay = frame.copy()
    overlay[green] = (40, 175, 65)
    overlay[yellow] = (30, 175, 230)
    overlay = cv2.addWeighted(frame, .65, overlay, .35, 0)
    cv2.putText(overlay, 'RGB COLOUR PROXY - NOT DIAGNOSIS' if usable else 'RECAPTURE: QUALITY REJECTED',
                (8, 24), cv2.FONT_HERSHEY_SIMPLEX, .48, (240, 240, 240), 1)
    interpretation = ('Maturity-stage yellowing may be normal senescence; inspect pods and seed moisture.'
                      if ctx.crop == 'soybean' and ctx.stage == 'R7_R8' else
                      'Colour changes need ground inspection: lighting, weeds, soil, stress and disease may look similar.')
    if ctx.crop == 'apple':
        interpretation += ' Fruit colour is cultivar-dependent and cannot confirm apple maturity.'
    return dict(image_sha256=digest, usable=usable, quality=quality,
                metrics=metrics, interpretation=interpretation, object_count=None, disease=None,
                maturity=None, model_accuracy=None), overlay

def summarize_frames(frames):
    accepted = [f['metrics'] for f in frames if f['usable']]
    metrics = {}
    if accepted:
        for key in accepted[0]:
            values = [f[key] for f in accepted]
            metrics[key] = dict(median=round(float(np.median(values)), 4),
                                p10=round(float(np.percentile(values, 10)), 4),
                                p90=round(float(np.percentile(values, 90)), 4))
    return dict(status='review_required' if accepted else 'insufficient_quality',
                sampled_frames=len(frames), accepted_frames=len(accepted), rejected_frames=len(frames)-len(accepted),
                rgb_metrics=metrics, unique_object_count=None,
                note='Percentiles describe sampled views, not confidence intervals or independent plants. Repeated views are never summed as fruit/pod counts.')

def report(ctx, frames, source):
    by_index = {x.frame_index: x for x in ctx.frame_locations}
    features = []
    solar_samples = []
    for frame in frames:
        loc = by_index.get(frame.get('frame_index', 0))
        if loc is None:
            continue
        solar = solar_position(loc.captured_at, loc.latitude, loc.longitude)
        solar_samples.append(solar['elevation_deg'])
        coordinates = [loc.longitude, loc.latitude]
        if loc.altitude_wgs84_m is not None:
            coordinates.append(loc.altitude_wgs84_m)
        features.append(dict(type='Feature', id=f'{ctx.mission_id}:{ctx.drone_id}:{loc.capture_id}',
            geometry=dict(type='Point', coordinates=coordinates), properties=dict(
                field_id=ctx.field_id, mission_id=ctx.mission_id, drone_id=ctx.drone_id,
                capture_id=loc.capture_id, captured_at=loc.captured_at.isoformat(),
                horizontal_accuracy_m=loc.horizontal_accuracy_m, crop=ctx.crop, stage=ctx.stage,
                geometry_role='camera_position_NOT_crop_location', usable=frame['usable'], metrics=frame['metrics'],
                solar_position=solar)))
    light_support = [frame['quality']['light_support_pct'] for frame in frames if 'light_support_pct' in frame['quality']]
    illumination = dict(
        method=RGB_METHOD, solar_frames=len(solar_samples),
        elevation_range_deg=[min(solar_samples),max(solar_samples)] if solar_samples else None,
        median_light_support_pct=round(float(np.median(light_support)), 1) if light_support else None,
    )
    return dict(version='1.1', rgb_method=RGB_METHOD, illumination=illumination,
                context=ctx.model_dump(mode='json'), source=source,
                spatial=dict(type='FeatureCollection', features=features),
                reconstruction=dict(status='not_reconstructed',
                    required=['overlapping original photos', 'camera intrinsics and poses', 'RTK/GCP plus independent checkpoints', 'photogrammetry mesh/point cloud and quality report'],
                    note='Camera GPS is not a crop surface coordinate. Project observations onto a validated mesh before making a 3D crop heatmap. IDs support multi-drone provenance, not flight coordination.'),
                monitoring=monitoring_plan(ctx), summary=summarize_frames(frames), frames=frames,
                yield_estimate=yield_scenarios(ctx),
                validation=dict(status='not_field_validated', disease_accuracy=None, yield_error=None,
                                required='Independent orchard/field-season holdout with ground labels and weighed harvest.'))

"""Report-level provenance and repeat-visit screening, never 3D registration or diagnosis."""
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from crop_monitoring import MonitoringContext, StrictModel, summarize_frames


class RGBMetrics(StrictModel):
    green_pixel_pct: float = Field(ge=0, le=100)
    yellow_pixel_pct: float = Field(ge=0, le=100)
    valid_colour_pct: float = Field(ge=0, le=100)
    normalized_excess_green: float = Field(ge=-1, le=2)


class ImportedFrame(BaseModel):
    # Exported frames include quality notes and previews; accept only the fields used here.
    model_config = ConfigDict(extra='ignore', allow_inf_nan=False)
    frame_index: int = Field(ge=0)
    image_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    usable: StrictBool
    metrics: Optional[RGBMetrics] = None

    @model_validator(mode='after')
    def check_metrics(self):
        if self.usable != (self.metrics is not None):
            raise ValueError('Only usable frames may contain RGB metrics')
        return self


class ImportedReport(BaseModel):
    model_config = ConfigDict(extra='ignore')
    version: Literal['1.1']
    rgb_method: Literal['legacy_hsv', 'chromatic_exposure_v2'] = 'legacy_hsv'
    context: MonitoringContext
    frames: List[ImportedFrame] = Field(min_length=1, max_length=180)

    @model_validator(mode='after')
    def unique_indices(self):
        if len({f.frame_index for f in self.frames}) != len(self.frames):
            raise ValueError('Frame indices must be unique within each report')
        hashes = {}
        for frame in self.frames:
            metrics = frame.model_dump(exclude={'frame_index'})
            if frame.image_sha256 in hashes and hashes[frame.image_sha256] != metrics:
                raise ValueError('Identical images have conflicting analysis values')
            hashes[frame.image_sha256] = metrics
        return self


class MergeRequest(StrictModel):
    reports: List[ImportedReport] = Field(min_length=2, max_length=20)


class CompareRequest(StrictModel):
    baseline: ImportedReport
    current: ImportedReport
    # Operator confirms actual spatial alignment/lighting. Matching IDs alone cannot prove this.
    comparable_capture_confirmed: StrictBool = False
    change_threshold_pp: float = Field(default=10, gt=0, le=100)


def _require_ids(ctx):
    if ctx.observed_on is None:
        raise ValueError('A verified observation date is required for aggregation/comparison')
    for name in ('field_id', 'mission_id', 'drone_id', 'plot_id', 'acquisition_profile'):
        if not getattr(ctx, name) or getattr(ctx, name) == 'unassigned':
            raise ValueError(f'{name} is required for report aggregation/comparison')


def _view_key(ctx):
    return (ctx.plot_id, ctx.acquisition_profile, ctx.view, tuple(ctx.roi or [0, 0, 1, 1]))


def merge_reports(request):
    first = request.reports[0].context
    observations, capture_keys, groups = {}, {}, {}
    input_frames = 0
    for report_index, item in enumerate(request.reports):
        if item.rgb_method != request.reports[0].rgb_method:
            raise ValueError('Use matching RGB analysis methods; reanalyze archived images to compare.')
        ctx = item.context
        _require_ids(ctx)
        for name in ('field_id', 'crop', 'cultivar', 'country', 'province', 'observed_on', 'stage'):
            if getattr(ctx, name) != getattr(first, name):
                raise ValueError(f'Cannot merge reports with different {name}')
        view_key = _view_key(ctx)
        group = groups.setdefault(view_key, dict(plot_id=ctx.plot_id, acquisition_profile=ctx.acquisition_profile,
                                  view=ctx.view, roi=ctx.roi, frames=[]))
        locations = {loc.frame_index: loc for loc in ctx.frame_locations}
        for frame in item.frames:
            input_frames += 1
            location = locations.get(frame.frame_index)
            origin = dict(report_index=report_index, mission_id=ctx.mission_id, drone_id=ctx.drone_id,
                          frame_index=frame.frame_index, camera_location=location.model_dump(mode='json') if location else None)
            if location:
                capture_key = (ctx.mission_id, ctx.drone_id, location.capture_id)
                if capture_key in capture_keys and capture_keys[capture_key] != frame.image_sha256:
                    raise ValueError('A capture ID refers to different images; correct the provenance before merging')
                capture_keys[capture_key] = frame.image_sha256
            key = (view_key, frame.image_sha256)
            if key in observations:
                if observations[key]['frame'] != frame.model_dump(exclude={'frame_index'}):
                    raise ValueError('Identical image and view have conflicting metrics; regenerate the reports')
                observations[key]['provenance'].append(origin)
                continue
            observation = dict(image_sha256=frame.image_sha256, plot_id=ctx.plot_id,
                               frame=frame.model_dump(exclude={'frame_index'}), provenance=[origin])
            observations[key] = observation
            group['frames'].append(frame.model_dump())
    summaries = []
    for group in groups.values():
        frames = group.pop('frames')
        summaries.append(dict(group, summary=summarize_frames(frames)))
    return dict(status='observations_merged', field_id=first.field_id, crop=first.crop,
                observed_on=str(first.observed_on), input_reports=len(request.reports), input_frames=input_frames,
                unique_image_views=len(observations), duplicate_image_views_removed=input_frames-len(observations),
                groups=summaries, observations=list(observations.values()), unique_plant_count=None,
                yield_kg_ha=None, reconstruction_status='not_reconstructed', integrity='uploaded_reports_not_authenticated',
                note='Only identical decoded images in the same view are deduplicated. Overlapping views may show the same plants. Group statistics are not field-area estimates. Drone flight coordination and 3D registration are not performed.')


def compare_reports(request):
    baseline, current = request.baseline, request.current
    if baseline.rgb_method != current.rgb_method:
        raise ValueError('Use matching RGB analysis methods; reanalyze archived images to compare.')
    a, b = baseline.context, current.context
    _require_ids(a)
    _require_ids(b)
    for name in ('field_id', 'plot_id', 'crop', 'cultivar', 'country', 'province', 'view', 'acquisition_profile'):
        if getattr(a, name) != getattr(b, name):
            raise ValueError(f'Temporal comparison requires the same {name}')
    if _view_key(a) != _view_key(b):
        raise ValueError('Temporal comparison requires the same ROI')
    if b.observed_on <= a.observed_on:
        raise ValueError('Current observation must be after baseline observation')
    common = dict(field_id=b.field_id, plot_id=b.plot_id, crop=b.crop,
                  baseline_date=str(a.observed_on), current_date=str(b.observed_on),
                  threshold_pp=request.change_threshold_pp, thresholds_validated=False,
                  disease=None, pest=None, yield_kg_ha=None, changes={}, integrity='uploaded_reports_not_authenticated')
    if not request.comparable_capture_confirmed:
        return dict(common, status='capture_confirmation_required', action='Confirm the same ground footprint, view, exposure and comparable illumination before screening changes.')
    a_hashes = {f.image_sha256 for f in baseline.frames}
    if any(f.image_sha256 in a_hashes for f in current.frames):
        raise ValueError('An identical image occurs in both visits; provide independent captures')
    # Repeated identical frames must not bias a visit median.
    def summary(item):
        unique = {f.image_sha256: f.model_dump() for f in item.frames}
        return summarize_frames(list(unique.values()))
    before, after = summary(baseline), summary(current)
    if not before['accepted_frames'] or not after['accepted_frames']:
        return dict(common, status='insufficient_quality', action='Recapture: both visits need usable frames.')
    changes = {key: round(after['rgb_metrics'][key]['median']-before['rgb_metrics'][key]['median'], 4)
               for key in before['rgb_metrics']}
    common['changes'] = changes
    concerning = changes['green_pixel_pct'] <= -request.change_threshold_pp or changes['yellow_pixel_pct'] >= request.change_threshold_pp
    senescence = b.crop == 'soybean' and b.stage == 'R7_R8'
    if concerning and senescence:
        status = 'maturity_review'
        action = 'Yellowing may reflect normal soybean senescence. Check pod maturity and measured seed moisture; inspect unusual localized damage on the ground.'
    elif concerning:
        status = 'ground_inspection_suggested'
        action = 'Inspect this plot for canopy change, soil/water conditions, weeds and pests. Colour cannot identify the cause or support a pesticide decision.'
    else:
        status = 'no_threshold_crossing'
        action = 'Continue scheduled scouting. This result does not rule out pests or hidden damage.'
    return dict(common, status=status, action=action, baseline_summary=before, current_summary=after,
                note='Differences are percentage points for colour fractions and unitless for excess green. Thresholds are operator screening settings, not validated disease or yield predictors. Matching coverage still needs field verification.')

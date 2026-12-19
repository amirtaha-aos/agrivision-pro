import asyncio
from functools import lru_cache
from threading import BoundedSemaphore, Lock
from hashlib import sha256
import json
from pathlib import Path
from io import BytesIO

import cv2
import numpy as np
from PIL import Image
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from fastapi.responses import FileResponse, Response
from survey_operations import SurveyRequest, plan_survey, qgc_plan, resume_survey, trajectory_csv, skybrush_preview
from field_reporting import FieldReportRequest, field_report
from battery_supervisor import BatteryAssessment, assess_battery
from field_model import classify_frame
from live_foliage import foliage_candidates
from orthomosaic_report import ImageBounds, report_from_orthomosaic

router=APIRouter(prefix='/api/operations',tags=['Field operations'])

class SurveyResumeRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    survey: SurveyRequest
    sortie_number: int = Field(ge=1, strict=True)
    completed_sections: int = Field(ge=0, strict=True)


# Only deterministic survey geometry is cached. Never cache telemetry or battery state.
# Limit expensive computations and coalesce concurrent repeats of the same input.
_plan_slots = BoundedSemaphore(2)
_plan_locks = [Lock() for _ in range(32)]


@lru_cache(maxsize=8)
def _survey_json(key: str):
    return json.dumps(plan_survey(SurveyRequest.model_validate(json.loads(key))), allow_nan=False)


def _survey_snapshot(key: str):
    with _plan_locks[hash(key) % len(_plan_locks)], _plan_slots:
        data = _survey_json(key)
    # Downstream resume and export calls must never share mutable results.
    return json.loads(data)


@router.post('/plan')
async def plan(request: SurveyRequest):
    try:
        return await asyncio.to_thread(_survey_snapshot, request.model_dump_json(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _export_sortie(result, number, file_format, filename_prefix='sortie'):
    if not 1 <= number <= len(result['sorties']):
        raise HTTPException(422, 'Invalid sortie')
    if file_format == 'plan':
        payload = json.dumps(qgc_plan(result, number), allow_nan=False)
        media = 'application/json'
    elif file_format == 'csv':
        payload = trajectory_csv(result, number)
        media = 'text/csv'
    elif file_format == 'zip':
        payload = skybrush_preview(result, number)
        media = 'application/zip'
    else:
        raise HTTPException(422, 'Choose plan, csv or zip')
    filename = f'{filename_prefix}-{number}.{file_format}'
    return Response(payload, media_type=media, headers={
        'Content-Disposition': f'attachment; filename="{filename}"',
    })


@router.post('/export/{number}')
async def export(request: SurveyRequest, number: int, format: str = 'plan'):
    result = await plan(request)
    return _export_sortie(result, number, format)


@router.post('/resume')
async def resume(request: SurveyResumeRequest):
    original = await plan(request.survey)
    try:
        return await asyncio.to_thread(
            resume_survey, original, request.sortie_number, request.completed_sections,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post('/resume/export/{number}')
async def resume_export(request: SurveyResumeRequest, number: int, format: str = 'plan'):
    result = await resume(request)
    return _export_sortie(result, number, format, filename_prefix='resume-sortie')


@router.post('/report')
async def report(request:FieldReportRequest):
    try:
        return await asyncio.to_thread(field_report,request)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc

@router.get('/model')
async def model_status():
    root=Path(__file__).parent/'models/field_research'
    path=root/'evaluation.json'
    if not path.exists():
        return dict(status='training_not_completed',field_validated=False)
    result = json.loads(path.read_text())
    count_evaluation = root/'soybean_count_evaluation.json'
    if count_evaluation.is_file():
        results = json.loads(count_evaluation.read_text())
        result['soybean_plot_count'] = {
            key:results[key] for key in ('status','plots','test_mae','test_rmse','train_mean_baseline_mae','paper')
        }
    return result

@router.post('/battery')
async def battery(request:BatteryAssessment):
    try:
        return assess_battery(request)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc

def _count_seedling_plot(frame):
    from train_soybean_plot_count import estimate_seedling_plot
    return estimate_seedling_plot(frame)


@router.post('/inspect')
async def inspect(file:UploadFile=File(...),crop:str=Form('apple'),view:str=Form('canopy')):
    if view == 'seedling_plot' and crop == 'soybean':
        frame, _ = await decoded_image(file)
        count = await asyncio.to_thread(_count_seedling_plot, frame)
        return dict(filename=file.filename, seedling_plot_count=count, field_validated=False)
    if crop not in ('apple','soybean') or view not in ('canopy','leaf'):
        raise HTTPException(422,'Choose apple/soybean and canopy/leaf')
    frame, _ = await decoded_image(file)
    domain = ('apple' if view == 'leaf' else 'apple_canopy') if crop == 'apple' else ('soybean_leaf' if view == 'leaf' else 'soybean_uav')
    prediction=await asyncio.to_thread(classify_frame,frame,domain)
    objects=await asyncio.to_thread(foliage_candidates,frame,crop=='apple') if view=='canopy' else []
    return dict(prediction=prediction,candidates=objects,visible_candidates=len(objects),
                georeferenced=False,field_validated=False,filename=file.filename,
                warning='Image-only observations have no ground position and cannot populate a geographic report.')

async def decoded_image(file, *, include_digest=False):
    content=await file.read(16*1024**2+1)
    if len(content)>16*1024**2:
        raise HTTPException(413,'Image exceeds 16 MiB')
    return await asyncio.to_thread(_decode_image, content, include_digest)


def _decode_image(content, include_digest):
    try:
        with Image.open(BytesIO(content)) as im:
            if im.width*im.height>24_000_000:
                raise ValueError('Maximum 24 megapixels')
            frame=cv2.cvtColor(np.array(im.convert('RGB')),cv2.COLOR_RGB2BGR)
    except (ValueError,OSError,Image.DecompressionBombError) as exc:
        raise HTTPException(422,str(exc)) from exc
    return frame, sha256(content).hexdigest() if include_digest else None


@router.post('/orthomosaic')
async def orthomosaic(file:UploadFile=File(...), metadata:str=Form(...), crop:str=Form('apple')):
    if crop not in ('apple','soybean'):
        raise HTTPException(422,'Choose apple or soybean')
    try:
        data = json.loads(metadata)
        bounds = ImageBounds.model_validate(data.pop('bounds'))
        request = FieldReportRequest.model_validate(data)
        frame, digest = await decoded_image(file, include_digest=True)
        return await asyncio.to_thread(report_from_orthomosaic, frame, file.filename or 'image',
                                       crop, bounds, request, source_sha256=digest)
    except (KeyError, TypeError, ValueError, ValidationError) as exc:
        raise HTTPException(422,str(exc)) from exc


_PILOT_OUTPUT = Path(__file__).resolve().parent.parent / 'outputs/Souris-SITL-2026-11-20'
_PILOT_FILES = {
    'replay': ('Souris-SITL-replay.mp4', 'video/mp4'),
    'telemetry': ('Souris-SITL-telemetry.csv', 'text/csv'),
    'px4-log': ('Souris-SITL.ulg.gz', 'application/gzip'),
}


@router.get('/pilot-evidence')
def pilot_evidence():
    """Present a recorded simulator run independently of the selected field."""
    metrics = _PILOT_OUTPUT / 'Souris-SITL-results.json'
    if not metrics.is_file():
        raise HTTPException(404, 'Pilot simulator evidence is not installed')
    results = json.loads(metrics.read_text(encoding='utf-8'))
    return {
        'location': 'Souris, Prince Edward Island',
        'simulator': results['simulator'],
        'swaths_verified': len(results['swaths']),
        'flown_track_distance_m': results['flown_track_distance_m'],
        'simulated_flight_seconds': results['elapsed_simulated_flight_s'],
        'qgroundcontrol_import_verified': results['qgroundcontrol_plan_import_verified'],
        'geofence_uploaded': results['geofence_uploaded'],
        'files': [kind for kind, (filename, _) in _PILOT_FILES.items() if (_PILOT_OUTPUT / filename).is_file()],
    }


@router.get('/pilot-evidence/{kind}')
def pilot_evidence_file(kind: str):
    if kind not in _PILOT_FILES:
        raise HTTPException(404, 'Unknown simulator evidence file')
    filename, media_type = _PILOT_FILES[kind]
    file = _PILOT_OUTPUT / filename
    if not file.is_file():
        raise HTTPException(404, 'Simulator evidence file is not installed')
    return FileResponse(file, media_type=media_type, filename=filename,
                        content_disposition_type='inline' if kind == 'replay' else 'attachment')

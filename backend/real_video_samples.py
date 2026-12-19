"""Allowlisted local real-video demos. These are functional tests, not labeled benchmarks."""
import hashlib
import json
import os
import re
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse

from crop_monitoring import MonitoringContext

ROOT = Path(__file__).resolve().parent/'test_assets'/'real_videos'
REPORTS = Path(__file__).resolve().parent/'test_artifacts'/'real_videos'


def records():
    path=ROOT/'manifest.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else []


def sample_by_id(sample_id):
    if not re.fullmatch(r'[a-z0-9-]{1,80}',sample_id):
        raise HTTPException(404,'Unknown video sample')
    item=next((item for item in records() if item['id']==sample_id),None)
    if item is None:
        raise HTTPException(404,'Unknown video sample')
    return item


def asset(item, key):
    path=(ROOT/item[key]).resolve()
    if path.parent != ROOT.resolve() or not path.is_file():
        raise HTTPException(404,'Sample asset not installed')
    return path


def byte_range(value, size):
    match=re.fullmatch(r'bytes=(\d*)-(\d*)',value)
    if not match or not any(match.groups()):
        raise HTTPException(416,'Unsupported byte range',headers={'Content-Range':f'bytes */{size}'})
    left,right=match.groups()
    start=int(left) if left else max(0,size-int(right))
    end=min(int(right),size-1) if left and right else size-1
    if start>end or start>=size:
        raise HTTPException(416,'Range not satisfiable',headers={'Content-Range':f'bytes */{size}'})
    return start,end


def stream_range(path,start,end):
    with path.open('rb') as stream:
        stream.seek(start)
        remaining=end-start+1
        while remaining:
            data=stream.read(min(256*1024,remaining))
            if not data: break
            remaining-=len(data)
            yield data


def analysis_revision():
    digest=hashlib.sha256()
    for name in ('crop_monitoring.py','monitoring_api.py','real_video_samples.py','rgb_illumination.py','solar_geometry.py'):
        digest.update(Path(__file__).with_name(name).read_bytes())
    return digest.hexdigest()


# Bind reports to the source version actually loaded by this server process.
RUNTIME_REVISION = analysis_revision()


def saved_report(item):
    path=REPORTS/f'{item["id"]}.json'
    if not path.is_file(): return None
    payload=json.loads(path.read_text())
    if payload.get('test_evidence',{}).get('video_sha256') != item['sha256']: return None
    context=payload.get('context',{})
    if any(context.get(key)!=item.get(key) for key in ('crop','observed_on','country','province')): return None
    if context.get('view')!=item.get('view','aerial'): return None
    if context.get('stage','unknown')!=item.get('stage','unknown'): return None
    return payload


def make_sample_router(analyze_video):
    router=APIRouter(prefix='/samples',tags=['Real video samples'])

    @router.get('')
    def catalog():
        entries=[]
        revision=RUNTIME_REVISION
        for item in records():
            report=saved_report(item)
            entry={key:value for key,value in item.items() if key not in ('download_url','filename','poster','fruit_reference','plant_reference')}
            entry.update(media_url=f'/api/monitoring/samples/{item["id"]}/video',
                         poster_url=f'/api/monitoring/samples/{item["id"]}/poster',
                         available=(ROOT/item['filename']).is_file(),
                         fruit_reference_available=bool(item.get('fruit_reference') and (ROOT/item['fruit_reference']).is_file()),
                         plant_reference_available=bool(item.get('plant_reference') and (ROOT/item['plant_reference']).is_file()),
                         last_test=None)
            if report:
                evidence=report['test_evidence']
                entry['last_test']=dict(evidence,summary=report['summary'],
                    current_code=evidence.get('analysis_revision')==revision)
            entries.append(entry)
        weights = ROOT.parent.parent / 'models' / 'field_research'
        installed = {
            'orchard': (weights / 'apple_fruit_uav.pt').is_file(),
            'orchard-v2': (weights / 'apple_fruit_uav_v2.pt').is_file(),
            'soy-seedlings': (weights / 'soybean_seedlings_uav.pt').is_file(),
        }
        return dict(samples=entries, validation='depends_on_sample', installed_detectors=installed)

    @router.api_route('/{sample_id}/video',methods=['GET','HEAD'])
    def media(sample_id:str,request:Request):
        item = sample_by_id(sample_id)
        path = asset(item, 'filename')
        if item.get('kind') == 'image':
            if request.method == 'HEAD':
                return Response(headers={'Content-Length': str(path.stat().st_size)}, media_type='image/png')
            return FileResponse(path, media_type='image/png')
        size=path.stat().st_size
        headers={'Accept-Ranges':'bytes','Content-Length':str(size),'Cache-Control':'public, max-age=3600'}
        range_value=request.headers.get('range')
        if range_value:
            if len(range_value)>100:
                raise HTTPException(416,'Range too long')
            start,end=byte_range(range_value,size)
            headers.update({'Content-Range':f'bytes {start}-{end}/{size}','Content-Length':str(end-start+1)})
            if request.method=='HEAD': return Response(status_code=206,headers=headers,media_type='video/mp4')
            return StreamingResponse(stream_range(path,start,end),status_code=206,headers=headers,media_type='video/mp4')
        if request.method=='HEAD': return Response(headers=headers,media_type='video/mp4')
        return FileResponse(path,headers=headers,media_type='video/mp4')

    @router.get('/{sample_id}/poster')
    def poster(sample_id:str):
        return FileResponse(asset(sample_by_id(sample_id),'poster'),media_type='image/jpeg')

    @router.get('/{sample_id}/report')
    def previous(sample_id:str):
        payload=saved_report(sample_by_id(sample_id))
        if payload is None: raise HTTPException(404,'No saved test for this video')
        payload['test_evidence']['current_code']=payload['test_evidence'].get('analysis_revision')==RUNTIME_REVISION
        return payload

    @router.post('/{sample_id}/analyze')
    def run(sample_id:str):
        item=sample_by_id(sample_id)
        if item.get('kind') == 'image':
            raise HTTPException(422, 'Open the image in Live inspection to inspect seedlings')
        path=asset(item,'filename')
        with path.open('rb') as source: digest=hashlib.file_digest(source,'sha256').hexdigest()
        if digest != item['sha256']:
            raise HTTPException(409,'Video differs from its source manifest; reinstall or update provenance first')
        ctx=MonitoringContext(crop=item['crop'],stage=item.get('stage','unknown'),view=item.get('view','aerial'),observed_on=item['observed_on'],
                              country=item['country'],province=item['province'],field_id=f'DEMO-{sample_id}',
                              mission_id='public-footage-demo',drone_id='unknown')
        started=time.perf_counter()
        with path.open('rb') as source:
            payload=analyze_video(UploadFile(source,filename=path.name),ctx.model_dump_json(),48)
        payload['test_evidence']=dict(sample_id=sample_id,tested_at=datetime.now(timezone.utc).isoformat(),
            elapsed_seconds=round(time.perf_counter()-started,3),video_sha256=digest,
            analysis_revision=RUNTIME_REVISION,current_code=True,ground_truth_available=False,
            conclusion='pipeline_executed_not_field_accuracy',source_url=item['source_url'],author=item['author'],
            license_url=item['license_url'],published_on=item['published_on'],observed_on=item.get('observed_on'),
            limitations=item['limitations'],manual_review_note=item.get('review_note'))
        REPORTS.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w',dir=REPORTS,suffix='.json',delete=False,encoding='utf-8') as output:
            temp=output.name
            json.dump(payload,output,ensure_ascii=False)
        try: os.replace(temp,REPORTS/f'{sample_id}.json')
        finally:
            if os.path.exists(temp): os.unlink(temp)
        return payload

    return router

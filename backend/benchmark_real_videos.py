"""Exercise installed real videos through the same HTTP endpoints used by the dashboard."""
import json
import urllib.request
from datetime import date, timedelta
from pathlib import Path

BASE='http://127.0.0.1:8001/api/monitoring/samples'
OUT=Path(__file__).resolve().parent/'test_artifacts'/'real_videos'


def run():
    with urllib.request.urlopen(BASE,timeout=10) as response: catalog=json.load(response)
    assert len(catalog['samples'])>=3,'Install the selected real clips first'
    results=[]
    for sample in catalog['samples']:
        sample_id=sample['id']
        request=urllib.request.Request(BASE+f'/{sample_id}/video',headers={'Range':'bytes=0-1023'})
        with urllib.request.urlopen(request,timeout=10) as response:
            assert response.status==206 and len(response.read())==1024,'Playback range request failed'
        with urllib.request.urlopen(BASE+f'/{sample_id}/poster',timeout=10) as response:
            assert response.headers['Content-Type'].startswith('image/'),'Poster missing'
        request=urllib.request.Request(BASE+f'/{sample_id}/analyze',data=b'',method='POST')
        with urllib.request.urlopen(request,timeout=150) as response: result=json.load(response)
        assert result['context']['crop']==sample['crop']
        observed_on = sample.get('observed_on')
        assert result['context']['observed_on'] == observed_on
        next_observation = None
        if observed_on is not None:
            interval = timedelta(days=result['monitoring']['repeat_days'])
            next_observation = (date.fromisoformat(observed_on) + interval).isoformat()
        assert result['monitoring']['next_observation'] == next_observation
        assert result['yield_estimate']['kg_per_ha'] is None
        assert result['reconstruction']['status']=='not_reconstructed'
        assert all(frame['disease'] is None and frame['object_count'] is None for frame in result['frames'])
        assert result['frames'][0]['frame_index']==0
        assert result['frames'][-1]['frame_index']==result['source']['source_frame_count']-1
        assert len(result['previews'])<=4
        assert result['previews'][-1]['frame_index']==result['frames'][-1]['frame_index']
        summary=dict(id=sample_id,source_url=sample['source_url'],duration_seconds=sample['duration_seconds'],
            tested_at=result['test_evidence']['tested_at'],elapsed_seconds=result['test_evidence']['elapsed_seconds'],
            sampled=result['summary']['sampled_frames'],accepted=result['summary']['accepted_frames'],
            rejected=result['summary']['rejected_frames'],failed_indices=result['source']['failed_indices'],
            quality_flags=sorted({issue for frame in result['frames'] for issue in frame['quality']['issues']}),
            rgb_metrics=result['summary']['rgb_metrics'],video_sha256=result['test_evidence']['video_sha256'],
            conclusion='pipeline_executed_not_field_accuracy')
        results.append(summary)
        print(json.dumps({k:v for k,v in summary.items() if k not in ('rgb_metrics','video_sha256')},ensure_ascii=False),flush=True)
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/'benchmark_summary.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    with urllib.request.urlopen(BASE,timeout=10) as response: refreshed=json.load(response)
    assert all(s['last_test'] and s['last_test']['current_code'] for s in refreshed['samples'])


if __name__=='__main__': run()

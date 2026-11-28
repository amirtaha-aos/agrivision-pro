"""Download publicly licensed field clips selected for functional testing.

Run explicitly. No network access is performed by the dashboard sample API.
"""
import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent / 'test_assets' / 'real_videos'
SAMPLES = [
    dict(id='apple-canada-okanagan', crop='apple', title='Apple orchard · Okanagan, Canada',
         title_fa='باغ سیب · اوکاناگان، کانادا', author='Everett Bumstead',
         source_url='https://www.pexels.com/video/apple-orchard-by-drone-19666848/',
         download_url='https://videos.pexels.com/video-files/19666848/19666848-uhd_3840_2160_24fps.mp4',
         country='CA', province='British Columbia', location='Okanagan, BC, Canada (source description)',
         published_on='2023-12-29', observed_on=None, view='canopy',
         review_note='Low drone pass between fruit-bearing apple rows; includes sky and reflective ground sheets.',
         review_note_fa='عبور پایین بین ردیف‌های سیب میوه‌دار؛ آسمان و پوشش روشن زمین هم در تصویر هستند.'),
    dict(id='apple-orchard-rows', crop='apple', title='Apple orchard · rows from above',
         title_fa='باغ سیب · نمای هوایی ردیف‌ها', author='Sascha Weber',
         source_url='https://www.pexels.com/video/an-aerial-view-of-an-apple-orchard-28443564/',
         download_url='https://videos.pexels.com/video-files/28443564/12384744_3840_2160_60fps.mp4',
         country='ZZ', province='', location='Not verified', published_on='2024-09-15', observed_on=None, view='aerial',
         review_note='Overhead orchard rows; inter-row grass also contributes to green-pixel measurements.',
         review_note_fa='نمای بالای ردیف‌های باغ؛ چمن بین ردیف‌ها نیز در سهم پیکسل سبز محاسبه می‌شود.'),
    dict(id='soybean-growing-field', crop='soybean', title='Growing soybean plants · field view',
         title_fa='بوته‌های در حال رشد سویا · نمای مزرعه', author='suellen baker',
         source_url='https://www.pexels.com/video/soybean-crops-in-the-farmland-6622665/',
         download_url='https://videos.pexels.com/video-files/6622665/6622665-uhd_3840_2160_25fps.mp4',
         country='ZZ', province='', location='Not verified', published_on='2021-01-28', observed_on=None, view='canopy',
         review_note='Ground view of soybean rows; soil, shadows and movement affect whole-image colour fractions.',
         review_note_fa='نمای زمینی ردیف‌های سویا؛ خاک، سایه و حرکت بر سهم رنگ در کل تصویر اثر دارند.'),
]

def fetch():
    ROOT.mkdir(parents=True, exist_ok=True)
    (ROOT/'originals').mkdir(exist_ok=True)
    manifest_path=ROOT/'manifest.json'
    previous=json.loads(manifest_path.read_text(encoding='utf-8')) if manifest_path.exists() else []
    scripted_ids={source['id'] for source in SAMPLES}
    manifest=[]
    for source in SAMPLES:
        original=ROOT/'originals'/f'{source["id"]}.mp4'
        if not original.exists():
            partial=original.with_suffix('.part')
            try:
                subprocess.run(['curl','--fail','--location','--silent','--show-error','--max-time','180',
                    '--max-filesize',str(512*1024**2),'--output',str(partial),source['download_url']],check=True)
                partial.rename(original)
            finally:
                partial.unlink(missing_ok=True)
        video=ROOT/f'{source["id"]}.mp4'
        if not video.exists():
            # Full duration, no frame synthesis/crop/speed changes. Limit resolution for local playback.
            subprocess.run(['ffmpeg','-nostdin','-v','error','-n','-i',str(original),'-an',
                '-vf',"scale=w='min(iw,1920)':h='min(ih,1080)':force_original_aspect_ratio=decrease:force_divisible_by=2",
                '-c:v','libx264','-preset','fast','-crf','20','-pix_fmt','yuv420p','-movflags','+faststart',str(video)],check=True)
        poster=ROOT/f'{source["id"]}.jpg'
        if not poster.exists():
            subprocess.run(['ffmpeg','-nostdin','-v','error','-n','-ss','2','-i',str(video),
                            '-frames:v','1','-vf','scale=640:-2',str(poster)],check=True)
        probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0',
            '-show_entries','stream=width,height,r_frame_rate,nb_frames:format=duration','-of','json',str(video)]))
        with video.open('rb') as handle: digest=hashlib.file_digest(handle,'sha256').hexdigest()
        with original.open('rb') as handle: original_digest=hashlib.file_digest(handle,'sha256').hexdigest()
        record=dict(source, filename=video.name, poster=poster.name, sha256=digest, original_sha256=original_digest,
                    license='Pexels License', license_url='https://www.pexels.com/license/',
                    duration_seconds=float(probe['format']['duration']), width=probe['streams'][0]['width'],
                    height=probe['streams'][0]['height'], bytes=video.stat().st_size,
                    modifications='Full clip, scaled to fit 1920×1080; H.264 CRF20; audio removed. Original retained locally.',
                    stage='unknown', crop_basis='publisher_description', ground_truth_available=False,
                    limitations='Real stock footage for pipeline testing. No verified crop stage, capture date, disease labels, yield, camera calibration or GPS. Not a field-accuracy benchmark.')
        manifest.append(record)
        print(json.dumps({key:record[key] for key in ['id','duration_seconds','width','height','bytes']}),flush=True)
    manifest.extend(record for record in previous if record['id'] not in scripted_ids
                    and record['id'] != 'soybean-harvest'
                    and (ROOT/record['filename']).is_file() and (ROOT/record['poster']).is_file())
    temporary=ROOT/'manifest.json.tmp'
    temporary.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    temporary.replace(ROOT/'manifest.json')

if __name__=='__main__': fetch()

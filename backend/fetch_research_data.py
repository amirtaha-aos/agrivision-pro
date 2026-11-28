"""Fetch a reproducible first training cohort from attributed CC BY 4.0 sources."""
import concurrent.futures
import hashlib
from io import BytesIO
import json
from pathlib import Path
import random
import time
from urllib.parse import quote, urlencode
from urllib.request import urlopen

from PIL import Image

ROOT = Path(__file__).resolve().parent / 'datasets/research'
ROOT.mkdir(parents=True, exist_ok=True)


def read(url):
    for attempt in range(4):
        try:
            with urlopen(url, timeout=45) as response:
                return response.read()
        except Exception:
            if attempt == 3:
                raise
            time.sleep(2**attempt)


def save(item):
    crop, label, identity, url = item
    path = ROOT / crop / label / (hashlib.sha256(identity.encode()).hexdigest()[:24]+'.jpg')
    if not path.exists():
        raw = read(url)
        image = Image.open(BytesIO(raw)).convert('RGB')
        image.thumbnail((512, 512))
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix('.part')
        image.save(temp, format='JPEG', quality=92)
        temp.replace(path)
    return dict(crop=crop, label=label, file=str(path.relative_to(ROOT)), source=identity,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def main():
    rng = random.Random(20261118)
    tree = json.loads(read('https://api.github.com/repos/JasonYangCode/AppleLeaf9/git/trees/main?recursive=1'))
    revision = tree['sha']
    grouped = {}
    for entry in tree['tree']:
        name = entry['path']
        if '/' in name and name.lower().endswith(('.jpg', '.png', '.jpeg')):
            label = name.split('/')[0].lower().replace(' ', '_')
            grouped.setdefault(label, []).append(name)
    jobs = []
    for label, names in sorted(grouped.items()):
        for name in rng.sample(sorted(names), min(220, len(names))):
            url = 'https://raw.githubusercontent.com/JasonYangCode/AppleLeaf9/'+revision+'/'+quote(name)
            jobs.append(('apple', label, url, url))
    print('Apple training cohort', len(jobs), flush=True)
    records = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for record in pool.map(save, jobs):
            records.append(record)
            if len(records)%100 == 0:
                print('Downloaded', len(records), flush=True)
    for domain in ['leaf', 'uav']:
        dataset = 'Project-AgML/MH_SoyaHealthVision_disease_classification_'+domain
        groups = {}
        offset = 0
        total = 1
        while offset < total:
            query = urlencode(dict(dataset=dataset, config='default', split='train', offset=offset, length=100))
            page = json.loads(read('https://datasets-server.huggingface.co/rows?'+query))
            total = page['num_rows_total']
            names = next(f['type']['names'] for f in page['features'] if f['name']=='label')
            jobs = []
            for row in page['rows']:
                label = names[row['row']['label']].lower()
                if groups.get(label, 0) >= 220:
                    continue
                identity = dataset+'/'+str(row['row_idx'])
                jobs.append(('soybean_'+domain,label,identity,row['row']['image']['src']))
                groups[label] = groups.get(label,0)+1
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                records.extend(pool.map(save,jobs))
            offset += 100
            print(domain,offset,'/',total,groups,flush=True)
    manifest = dict(sources={
        'apple':dict(url='https://github.com/JasonYangCode/AppleLeaf9',revision=revision,license='CC BY 4.0',citation='Yang, Duan and Wang (2022), doi:10.3390/agronomy12112784'),
        'soybean':dict(url='https://data.mendeley.com/datasets/hkbgh5s3b7/1',license='CC BY 4.0',citation='Shinde et al. (2025), doi:10.1016/j.dib.2025.111517')},
        cohort='First development cohort, up to 220 images per class. Soybean follows dataset row order.',images=records)
    temp = ROOT/'manifest.tmp'
    temp.write_text(json.dumps(manifest,indent=2))
    temp.replace(ROOT/'manifest.json')
    print('Manifest ready',len(records),flush=True)


if __name__=='__main__':
    main()

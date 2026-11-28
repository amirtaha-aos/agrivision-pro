"""Local OpenDroneMap bridge. Preview by default; execution requires --execute.

Input project/images must contain original overlapping photos from one survey.
No model is synthesized when Docker, imagery or control data is absent.
"""
import argparse
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

OUTPUT_DIRS = ('opensfm', 'odm_meshing', 'odm_texturing', 'odm_georeferencing', 'odm_orthophoto', 'odm_dem')

def prepare(project, image):
    project = Path(project).resolve(strict=True)
    if not image.startswith('opendronemap/odm:') and not image.startswith('opendronemap/odm@sha256:'):
        raise ValueError('Select an explicit opendronemap/odm tag or digest already installed locally')
    if any((project / name).exists() for name in OUTPUT_DIRS):
        raise ValueError('Existing reconstruction found. Use a new survey directory to preserve it.')
    photos = sorted(p for p in (project / 'images').glob('*') if p.suffix.lower() in {'.jpg','.jpeg','.tif','.tiff','.dng'} and p.is_file())
    if len(photos) < 3:
        raise ValueError('At least three overlapping original photographs are needed; an actual field survey usually needs many more')
    digests = set()
    for photo in photos:
        if photo.is_symlink():
            raise ValueError('Copy original photos into images; external symlinks are not mounted')
        with photo.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if digest in digests:
            raise ValueError(f'Duplicate photograph: {photo.name}')
        digests.add(digest)
    command=['docker','run','--rm','--pull=never','--network=none',
             '-v',f'{project}:/datasets/scan', '-v',f'{project / "images"}:/datasets/scan/images:ro',
             image,'--project-path','/datasets','scan','--dsm','--gltf','--3d-tiles','--max-concurrency','2']
    if (project/'gcp_list.txt').is_file():
        command += ['--gcp','/datasets/scan/gcp_list.txt']
    return dict(command=command, original_photos=len(photos), sources_mounted_read_only=True,
        free_bytes=shutil.disk_usage(project).free,
        status='prepared_not_reconstructed',
        required='Verify overlap, calibration, georeferencing and independent checkpoints. Mixed drone images must belong to one survey and retain distinct names/camera metadata.',
        expected_artifacts=['odm_texturing (textured mesh / GLB)', 'odm_georeferencing (point cloud)', 'odm_orthophoto (orthomosaic)', 'odm_dem (DSM)'],
        documentation='https://docs.opendronemap.org/arguments/')

def execute(plan, project):
    if not shutil.which('docker'):
        raise RuntimeError('Docker executable is not installed')
    if plan['free_bytes'] < 20 * 1024**3:
        raise RuntimeError('ODM requires at least 20 GiB free; larger surveys require more')
    subprocess.run(['docker','info'],check=True,stdout=subprocess.DEVNULL)
    # No automatic image download or mounting of unrelated host folders.
    subprocess.run(plan['command'],check=True)
    project=Path(project)
    artifacts=[str(p.relative_to(project)) for name in OUTPUT_DIRS for p in (project/name).rglob('*')
               if p.is_file() and p.suffix.lower() in {'.glb','.obj','.ply','.laz','.tif'}]
    if not artifacts:
        raise RuntimeError('ODM exited without expected geometry artifacts')
    return dict(status='reconstructed_pending_checkpoint_validation',artifacts=artifacts,
                crop_overlay_status='not_projected', note='A successful mesh is not proof of positional accuracy or crop diagnosis.')

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project',type=Path)
    parser.add_argument('--image',required=True,help='Locally installed ODM image tag or digest')
    parser.add_argument('--execute',action='store_true')
    args=parser.parse_args()
    plan=prepare(args.project,args.image)
    print(json.dumps(execute(plan,args.project) if args.execute else plan,indent=2))

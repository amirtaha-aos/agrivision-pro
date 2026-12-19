"""Install the public AgriVision model release without replacing local training."""
import hashlib
import io
import os
from pathlib import Path
import tarfile
import tempfile
from urllib.request import urlopen

RELEASE = 'https://github.com/amirtaha-aos/agrivision-pro/releases/download/v2026.11.28/AgriVision-Pro-Models.tar.gz'
SHA256 = '6633df4ee46fe04ca223b9b08de1f8805dfe3b815262cafb1f4d47224ac0a680'


def install(data, backend):
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError('Model archive differs from the published release')
    root = Path(backend).resolve()
    installed = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
        for member in archive:
            if member.isdir():
                continue
            path = root / member.name
            if (not member.isfile() or path.suffix not in {'.pt', '.json'}
                    or not path.resolve().is_relative_to(root / 'models') or path.is_symlink()):
                raise ValueError('Invalid entry in model archive')
            data = archive.extractfile(member).read()
            if path.exists():
                if path.read_bytes() != data:
                    print(f'Kept modified local file {member.name}')
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent) as temp:
                temp.write(data)
                temp.flush()
                os.fsync(temp.fileno())
                # Publish a complete file and never overwrite a local result.
                os.link(temp.name, path)
            installed += 1
    return installed


if __name__ == '__main__':
    try:
        with urlopen(RELEASE, timeout=60) as response:
            payload = response.read(6 * 1024 * 1024)
        count = install(payload, Path(__file__).parent)
        print(f'AgriVision release verified. Installed {count} new files.')
    except (OSError, ValueError, tarfile.TarError) as error:
        raise SystemExit(f'Model installation failed. {error}') from error

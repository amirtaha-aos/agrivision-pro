#!/usr/bin/env python3
"""Run the local dashboard and both APIs until Ctrl+C."""
import argparse
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port-offset', type=int, default=0, help='Add this offset to all three local ports')
    parser.add_argument('--no-browser', action='store_true', help='Run without opening a browser window')
    parser.add_argument('--cloud', action='store_true',
                        help='Also connect these APIs to the authenticated AgriVision Pages dashboard')
    parser.add_argument('--install-models', action='store_true',
                        help='Verify and install the public AgriVision model bundle before startup')
    args = parser.parse_args()
    if not 0 <= args.port_offset <= 65535 - 8001:
        parser.error('port offset is outside the available TCP port range')
    cloud_dir = ROOT / 'deploy/cloudflare'
    if args.cloud:
        if args.port_offset:
            parser.error('--cloud uses the station on ports 8000 and 8001 only')
        if not (cloud_dir / 'node_modules/ws').is_dir() or not shutil.which('node'):
            parser.error('Install Node and run npm ci --prefix deploy/cloudflare before using --cloud')
        if not (Path.home() / 'Library/Application Support/AgriVision Pro/pages-origin.key').is_file():
            parser.error('Missing field station key. See deploy/cloudflare/README.md')
    web_port = 3000 + args.port_offset
    api_port = 8000 + args.port_offset
    image_port = 8001 + args.port_offset
    url = f'http://localhost:{web_port}'
    python = ROOT / 'backend/venv311/bin/python'
    npm = shutil.which('npm')
    if not python.exists() or not npm or not (ROOT / 'dashboard/node_modules').is_dir():
        print('Missing dependencies. Expected backend/venv311 and dashboard/node_modules, plus npm.', flush=True)
        return 1
    services = [
        ('backend', api_port, ROOT / 'backend', [str(python), '-m', 'uvicorn', 'mavlink_api:app', '--host', '127.0.0.1', '--port', str(api_port)], '/docs'),
        ('image-processor', image_port, ROOT / 'backend', [str(python), '-m', 'uvicorn', 'image_processor:app', '--host', '127.0.0.1', '--port', str(image_port)], '/api/camera/status'),
        ('dashboard', web_port, ROOT / 'dashboard', [npm, 'start'], '/'),
    ]
    for name, port, *_ in services:
        with socket.socket() as probe:
            if probe.connect_ex(('127.0.0.1', port)) == 0:
                print(f'Port {port} is already in use. Stop the existing {name} terminal before starting again. Dashboard: {url}', flush=True)
                return 1
    if args.install_models:
        result = subprocess.run([str(python), str(ROOT / 'backend/install_models.py')])
        if result.returncode:
            return result.returncode
    logs = ROOT / 'logs'
    logs.mkdir(exist_ok=True)
    env = dict(os.environ, BROWSER='none', HOST='127.0.0.1', PORT=str(web_port), PYTHONUNBUFFERED='1',
               OMP_NUM_THREADS='3', MPLBACKEND=os.environ.get('MPLBACKEND', 'Agg'))
    if args.port_offset:
        env.update(REACT_APP_MAVLINK_PORT=str(api_port), REACT_APP_IMAGE_PORT=str(image_port))
    processes = []
    handles = []

    def stop_requested(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop_requested)
    try:
        for name, port, folder, command, path in services:
            handle = (logs / f'{name}.log').open('a')
            handles.append(handle)
            process = subprocess.Popen(command, cwd=folder, env=env, stdin=subprocess.DEVNULL,
                                       stdout=handle, stderr=subprocess.STDOUT, start_new_session=True)
            processes.append((name, process))
        print(f'Starting AgriVision. Logs: {logs}', flush=True)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        pending = {name: f'http://127.0.0.1:{port}{path}' for name, port, _, _, path in services}
        deadline = time.monotonic() + 150
        while True:
            for name, process in processes:
                if process.poll() is not None:
                    raise RuntimeError(f'{name} exited. See {logs / (name + ".log")}')
            for name, endpoint in list(pending.items()):
                try:
                    with opener.open(endpoint, timeout=1) as response:
                        if response.status == 200:
                            del pending[name]
                except (OSError, urllib.error.URLError):
                    pass
            if not pending:
                break
            if time.monotonic() > deadline:
                raise RuntimeError('Startup timed out for ' + ', '.join(pending))
            time.sleep(.5)
        if args.cloud:
            handle = (logs / 'agri-station.log').open('a')
            handles.append(handle)
            connector = subprocess.Popen(['node', 'station/connect.mjs'], cwd=cloud_dir, env=env,
                                         stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT,
                                         start_new_session=True)
            processes.append(('agri-station', connector))
            print('Connecting to https://agrivision-pro.pages.dev/ (see logs/agri-station.log)', flush=True)
        print(f'AgriVision is ready: {url}\nBackend: http://127.0.0.1:{api_port}\nImage processing: http://127.0.0.1:{image_port}\nPress Ctrl+C to stop all services.', flush=True)
        if sys.platform == 'darwin' and not args.no_browser:
            subprocess.run(['/usr/bin/open', url], check=False)
        while True:
            for name, process in processes:
                if process.poll() is not None:
                    raise RuntimeError(f'{name} exited. See {logs / (name + ".log")}')
            time.sleep(1)
    except KeyboardInterrupt:
        print('\nStopping AgriVision...', flush=True)
    except (OSError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr, flush=True)
        return 1
    finally:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        for _, process in processes:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        deadline = time.monotonic() + 10
        for _, process in processes:
            try:
                process.wait(timeout=max(.1, deadline-time.monotonic()))
            except subprocess.TimeoutExpired:
                pass
        for _, process in processes:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
        for handle in handles:
            handle.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())

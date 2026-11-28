#!/usr/bin/env python3
"""Run the local dashboard and both APIs until Ctrl+C."""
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
URL = 'http://localhost:3000'


def main():
    python = ROOT / 'backend/venv311/bin/python'
    npm = shutil.which('npm')
    if not python.exists() or not npm or not (ROOT / 'dashboard/node_modules').is_dir():
        print('Missing dependencies. Expected backend/venv311 and dashboard/node_modules, plus npm.', flush=True)
        return 1
    services = [
        ('backend', 8000, ROOT / 'backend', [str(python), '-m', 'uvicorn', 'mavlink_api:app', '--host', '127.0.0.1', '--port', '8000'], '/docs'),
        ('image-processor', 8001, ROOT / 'backend', [str(python), '-m', 'uvicorn', 'image_processor:app', '--host', '127.0.0.1', '--port', '8001'], '/api/camera/status'),
        ('dashboard', 3000, ROOT / 'dashboard', [npm, 'start'], '/'),
    ]
    for name, port, *_ in services:
        with socket.socket() as probe:
            if probe.connect_ex(('127.0.0.1', port)) == 0:
                print(f'Port {port} is already in use. Stop the existing {name} terminal before starting again. Dashboard: {URL}', flush=True)
                return 1
    logs = ROOT / 'logs'
    logs.mkdir(exist_ok=True)
    env = dict(os.environ, BROWSER='none', HOST='127.0.0.1', PORT='3000', PYTHONUNBUFFERED='1',
               OMP_NUM_THREADS='3', MPLBACKEND=os.environ.get('MPLBACKEND', 'Agg'))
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
        print(f'AgriVision is ready: {URL}\nBackend: http://127.0.0.1:8000\nImage processing: http://127.0.0.1:8001\nPress Ctrl+C to stop all three services.', flush=True)
        if sys.platform == 'darwin':
            subprocess.run(['/usr/bin/open', URL], check=False)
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

"""Run or test the three GNOME services from one checkout."""

import argparse
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.error import URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parent
SERVICES = (
    ('GNOMEbusiness', ROOT, '/api/health'),
    ('GNOMEdata', ROOT / 'GNOMEdata', '/health'),
    ('GNOMEagents', ROOT / 'GNOMEagents', '/health'),
)


def run_tests():
    failed = False
    with TemporaryDirectory() as scratch:
        env = dict(os.environ, GNOME_AGENT_MEMORY_DB=str(Path(scratch) / 'agent_memory.db'))
        for name, directory, _ in SERVICES:
            print(f'Testing {name}', flush=True)
            result = subprocess.call(
                [sys.executable, '-X', 'utf8', '-m', 'pytest', '-q', 'tests'],
                cwd=directory, env=env,
            )
            failed |= result != 0
    return int(failed)


def wait_for_health(name, process, url):
    deadline = time.monotonic() + 20
    while process.poll() is None and time.monotonic() < deadline:
        try:
            with urlopen(url, timeout=1) as response:
                if response.status == 200:
                    return
        except (URLError, TimeoutError):
            time.sleep(0.2)
    raise RuntimeError(f'{name} failed to start at {url}')


def run_stack(with_worker, base_port=8000):
    env = dict(os.environ, GNOME_ENV='development', PYTHONUTF8='1')
    business_url = f'http://127.0.0.1:{base_port}'
    env.update(GNOMEBUSINESS_URL=business_url, GNOMEDATA_URL=f'http://127.0.0.1:{base_port + 1}')
    if with_worker and not env.get('GNOME_AGENT_TOKEN', '').strip():
        raise RuntimeError('Set GNOME_AGENT_TOKEN before starting with --worker')

    for port, (name, _, _) in enumerate(SERVICES, start=base_port):
        with socket.socket() as probe:
            try:
                probe.bind(('127.0.0.1', port))
            except OSError as error:
                raise RuntimeError(f'{name} cannot bind to 127.0.0.1:{port}: {error}') from error

    children = []
    try:
        for port, (name, directory, health_path) in enumerate(SERVICES, start=base_port):
            process = subprocess.Popen(
                [sys.executable, '-m', 'uvicorn', 'app.main:app',
                 '--host', '127.0.0.1', '--port', str(port)], cwd=directory, env=env,
            )
            children.append((name, process))
            wait_for_health(name, process, f'http://127.0.0.1:{port}{health_path}')
        if with_worker:
            env.setdefault('GNOME_AGENT_MEMORY_DB', str(ROOT / 'GNOMEagents' / 'data' / 'agent_memory.db'))
            process = subprocess.Popen(
                [sys.executable, '-m', 'app.smash', 'work'],
                cwd=ROOT / 'GNOMEagents', env=env,
            )
            children.append(('GNOMEagents worker', process))
        print(f'GNOME stack ready at {business_url}', flush=True)
        while True:
            for name, process in children:
                if process.poll() is not None:
                    raise RuntimeError(f'{name} exited with status {process.returncode}')
            time.sleep(0.25)
    except KeyboardInterrupt:
        return 0
    finally:
        for _, process in reversed(children):
            if process.poll() is None:
                process.terminate()
        for _, process in reversed(children):
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    run = commands.add_parser('run', help='start the local development stack')
    run.add_argument('--worker', action='store_true', help='also run the authenticated job worker')
    run.add_argument('--base-port', type=int, default=8000, help='first of three consecutive ports')
    commands.add_parser('test', help='run each service test suite in isolation')
    args = parser.parse_args()
    if args.command == 'test':
        return run_tests()
    if not 1 <= args.base_port <= 65533:
        run.error('--base-port must be between 1 and 65533')
    try:
        return run_stack(args.worker, args.base_port)
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())

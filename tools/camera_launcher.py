#!/usr/bin/env python3
"""Persistent LIBRO camera supervisor. Credentials remain in process memory."""
import argparse
import fcntl
import getpass
import hashlib
import http.client
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
from threading import Event, Thread
import time

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / 'outputs' / 'launcher'
LOCK = RUNTIME / 'camera.lock'
STATE = RUNTIME / 'state.json'
STOP = Event()
STARTED_REVISION = None


def source_revision():
    """Hash deployed code, never credentials, images, sessions or local settings."""
    paths = [Path(__file__).resolve()]
    for folder in ('upload', 'camera'):
        paths.extend(p for p in (ROOT / folder).glob('*') if p.suffix in ('.py', '.html', '.js'))
    digest = hashlib.sha256()
    for path in sorted(set(paths)):
        digest.update(str(path.relative_to(ROOT)).encode()+b'\0')
        digest.update(path.read_bytes()+b'\0')
    return digest.hexdigest()


def read_api_key(args):
    key = sys.stdin.readline(4097).rstrip('\r\n') if args.key_stdin else os.environ.get('HW_API_KEY', '')
    if not key and not args.key_stdin and sys.stdin.isatty():
        key = getpass.getpass('AI API key (hidden): ' if args.mode == 'ai' else 'Backend API key (hidden): ')
    if not key or len(key) > 4096 or any(ord(c) < 32 or ord(c) > 126 for c in key):
        print('API key missing or invalid. Existing server was left unchanged.', flush=True)
        return None
    return key


def process_stamp(pid):
    try:
        # Field 22: process start ticks; comm can contain spaces and parentheses.
        return Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def read_state():
    try:
        data = json.loads(STATE.read_text())
        if process_stamp(data['pid']) != data['stamp']:
            return None
        command = Path(f"/proc/{data['pid']}/cmdline").read_bytes().split(b'\0')
        allowed = (Path(__file__).resolve(), Path(__file__).with_name('libro_ai_demo_start.py').resolve())
        if not any(os.fsencode(str(path)) in command for path in allowed):
            return None
        try:
            data['current_source_revision'] = source_revision()
        except OSError:
            data['current_source_revision'] = None
        data['source_current'] = bool(data['current_source_revision']) and data.get('source_revision') == data['current_source_revision']
        return data
    except (OSError, ValueError, KeyError, TypeError):
        return None


def write_state(mode, ready):
    data = dict(pid=os.getpid(), stamp=process_stamp(os.getpid()), mode=mode,
                ready=ready, port=8765, root=str(ROOT), source_revision=STARTED_REVISION,
                backend_origin=backend_env(mode)['HW_BACKEND_URL'],
                data_directory=str(ROOT / ('outputs/ai-demo' if mode == 'ai' else 'outputs/openapi-preview')))
    temporary = STATE.with_suffix('.tmp')
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as handle:
        json.dump(data, handle)
    temporary.replace(STATE)


def backend_env(mode):
    env = os.environ.copy()
    # These values apply to this process only; shell/backend settings are preserved.
    env.update(HW_AUTH_HEADER='X-API-Key', HW_MAX_IMAGE_BYTES='20971520',
               HW_ALLOW_REMOTE='1', PYTHONUNBUFFERED='1')
    from upload.client import APPROVED_ORIGIN, AI_DEMO_ORIGIN
    env['HW_BACKEND_URL'] = AI_DEMO_ORIGIN if mode == 'ai' else APPROVED_ORIGIN
    env['HW_AI_DEMO'] = '1' if mode == 'ai' else '0'
    return env


def stop_server():
    state = read_state()
    if not state:
        print('No managed camera server is running.', flush=True)
        return 0
    os.kill(state['pid'], signal.SIGTERM)
    for _ in range(150):
        if process_stamp(state['pid']) != state['stamp'] or not read_state():
            print('Camera server stopped.', flush=True)
            return 0
        time.sleep(.1)
    print('Stop requested; shutdown still pending. No forced termination.', flush=True)
    return 1


def start(args):
    RUNTIME.mkdir(parents=True, exist_ok=True, mode=0o700)
    with LOCK.open('a+') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('A managed server is already running or starting. Use status/stop.', flush=True)
            return 2
        # Also protect an existing server started without this launcher.
        try:
            with socket.socket() as probe:
                probe.bind(('127.0.0.1', 8765))
        except OSError:
            print('Port 8765 is occupied. Existing processes were left untouched.', flush=True)
            return 2
        env = backend_env(args.mode)
        key = read_api_key(args)
        if key is None:
            return 1
        global STARTED_REVISION
        STARTED_REVISION = source_revision()
        env['HW_API_KEY'] = key
        # Do not forward the credential to logs, command arguments, or files.
        os.environ.update({k: env[k] for k in ('HW_BACKEND_URL', 'HW_API_KEY', 'HW_AUTH_HEADER',
                          'HW_MAX_IMAGE_BYTES', 'HW_ALLOW_REMOTE', 'HW_AI_DEMO')})
        del key
        stop_reason = ['running']
        def request_stop(signum, _frame):
            stop_reason[0] = 'signal-' + str(signum)
            STOP.set()
        for signum in (signal.SIGTERM, signal.SIGINT):
            signal.signal(signum, request_stop)
        signal.signal(signal.SIGHUP, signal.SIG_IGN if args.daemon_child else request_stop)
        if args.key_stdin and not args.daemon_child:
            def disconnected():
                try:
                    while sys.stdin.read(1):
                        pass
                finally:
                    stop_reason[0] = 'ssh-stdin-disconnected'
                    STOP.set()
            Thread(target=disconnected, daemon=True).start()
        write_state(args.mode, False)
        child = None
        logger = logging.getLogger('libro-supervisor-' + str(os.getpid()))
        logger.setLevel(logging.INFO)
        log_handler = RotatingFileHandler(RUNTIME / 'server.log', maxBytes=2_000_000, backupCount=3, encoding='utf-8')
        log_handler.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
        logger.addHandler(log_handler)
        logger.info('START mode=%s supervisor_pid=%s', args.mode, os.getpid())
        try:
            power = subprocess.run(['vcgencmd', 'get_throttled'], capture_output=True, text=True, timeout=2).stdout.strip()
            logger.info('POWER %s', power)
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            from upload.client import Client, UploadError
            client = Client.from_env(ROOT / 'outputs' / 'launcher' / 'unused-ledger.sqlite3')
            try:
                code, _, _ = client._request('GET', '/health')
                print(f'Health HTTP {code}', flush=True)
                logger.info('HEALTH http=%s', code)
            except UploadError as exc:
                print(f'Health failed (HTTP {exc.http_status}); check mode, API key, and server.', flush=True)
                logger.error('HEALTH_FAILED http=%s', exc.http_status)
                return 1
            if STOP.is_set():
                return 0
            directory = 'outputs/ai-demo' if args.mode == 'ai' else 'outputs/openapi-preview'
            restart_delay = 1
            while not STOP.is_set():
                write_state(args.mode, False)
                ready = Event()
                child = subprocess.Popen([sys.executable, '-u', '-m', 'upload.preview', '--camera',
                                          '--start-session', '--directory', directory],
                                         cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         text=True, start_new_session=True)
                current_child = child
                logger.info('CHILD_START pid=%s', child.pid)
                def output(process=current_child, ready_event=ready):
                    for line in process.stdout:
                        line = line.replace(env['HW_API_KEY'], '[REDACTED]')
                        logger.info(line.rstrip())
                        try:
                            if not args.daemon_child:
                                print(line, end='', flush=True)
                        except (BrokenPipeError, OSError):
                            pass
                        if line.startswith('Preview: http://127.0.0.1:8765'):
                            write_state(args.mode, True)
                            ready_event.set()
                            try:
                                print('LIBRO_READY', flush=True)
                            except (BrokenPipeError, OSError):
                                pass
                reader = Thread(target=output, daemon=True)
                reader.start()
                health_failures = 0
                next_health = time.monotonic() + 10
                started = time.monotonic()
                while child.poll() is None and not STOP.wait(.2):
                    if not ready.is_set():
                        if time.monotonic() - started > 60:
                            logger.error('STARTUP_TIMEOUT pid=%s; awaiting graceful shutdown before retry', child.pid)
                            break
                        continue
                    if time.monotonic() < next_health:
                        continue
                    connection = http.client.HTTPConnection('127.0.0.1', 8765, timeout=2)
                    try:
                        connection.request('GET', '/camera-status')
                        response = connection.getresponse()
                        healthy = response.status == 200
                        response.read(65536)
                    except (OSError, http.client.HTTPException):
                        healthy = False
                    finally:
                        connection.close()
                    health_failures = 0 if healthy else health_failures + 1
                    next_health = time.monotonic() + 10
                    if health_failures >= 3:
                        logger.error('WEB_UNRESPONSIVE pid=%s; restarting app without changing session', child.pid)
                        break
                if child.poll() is None:
                    child.send_signal(signal.SIGINT)
                    try:
                        child.wait(timeout=12)
                    except subprocess.TimeoutExpired:
                        logger.warning('Waiting for graceful camera shutdown; no second owner will be started')
                        child.wait()
                reader.join(timeout=2)
                logger.info('EXIT code=%s reason=%s', child.returncode, stop_reason[0])
                if STOP.is_set() or not args.daemon_child:
                    return child.returncode if child.returncode and not STOP.is_set() else 0
                write_state(args.mode, False)
                logger.warning('APP_RESTART in=%ss; saved sessions and pending photos retained', restart_delay)
                if STOP.wait(restart_delay):
                    break
                restart_delay = 1 if time.monotonic() - started > 60 else min(restart_delay * 2, 15)
            return 0
        finally:
            if child is not None and child.poll() is None:
                child.send_signal(signal.SIGINT)
                child.wait()
            state = read_state()
            if state and state['pid'] == os.getpid():
                STATE.unlink(missing_ok=True)
            os.environ.pop('HW_API_KEY', None)
            env.pop('HW_API_KEY', None)
            logger.removeHandler(log_handler)
            log_handler.close()


def detached_start(args):
    """SSH is a short control request; the authenticated server survives its EOF."""
    existing = read_state()
    if existing and existing['mode'] != args.mode:
        print('Another mode is running. Stop it explicitly before switching.', flush=True)
        return 2
    if not existing:
        key = read_api_key(args)
        if key is None:
            return 1
        RUNTIME.mkdir(parents=True, exist_ok=True, mode=0o700)
        bootstrap = RUNTIME / 'bootstrap.log'
        if bootstrap.exists() and bootstrap.stat().st_size > 1_000_000:
            bootstrap.replace(RUNTIME / 'bootstrap.log.1')
        fd = os.open(bootstrap, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        environment = os.environ.copy()
        environment['HW_API_KEY'] = key
        del key
        with os.fdopen(fd, 'ab', buffering=0) as output:
            process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), 'start',
                                        '--mode', args.mode, '--daemon-child'],
                                       cwd=ROOT, env=environment, stdin=subprocess.DEVNULL,
                                       stdout=output, stderr=subprocess.STDOUT, start_new_session=True,
                                       close_fds=True)
        environment.pop('HW_API_KEY', None)
    else:
        process = None
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline:
        state = read_state()
        if state and state['mode'] == args.mode and state['ready']:
            print('LIBRO_READY ' + json.dumps(state), flush=True)
            return 0
        if process is not None and process.poll() is not None:
            # A concurrent caller may already own the lock; use its same-mode server.
            if not state or state['mode'] != args.mode:
                print('Server startup failed; see outputs/launcher/server.log and bootstrap.log.', flush=True)
                return 1
        time.sleep(.2)
    print('Server still starting; reconnect will check existing state before retrying.', flush=True)
    return 1


def restart_server(args):
    """Acquire replacement credentials before graceful stop; never force a device owner."""
    key = read_api_key(args)
    if key is None:
        return 1
    previous = os.environ.get('HW_API_KEY')
    try:
        if stop_server() != 0:
            return 1
        os.environ['HW_API_KEY'] = key
        args.key_stdin = False
        return detached_start(args)
    finally:
        if previous is None:
            os.environ.pop('HW_API_KEY', None)
        else:
            os.environ['HW_API_KEY'] = previous
        del key


def main():
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    for action in ('start', 'restart'):
        launch = sub.add_parser(action)
        launch.add_argument('--mode', choices=('ai', 'backend'), default='ai')
        launch.add_argument('--key-stdin', action='store_true', help='Read one key line from SSH stdin')
        launch.add_argument('--detach', action='store_true', help='Run independently of the SSH control connection')
        launch.add_argument('--daemon-child', action='store_true', help=argparse.SUPPRESS)
    sub.add_parser('status')
    sub.add_parser('stop')
    args = parser.parse_args()
    if args.action == 'status':
        print(json.dumps(read_state() or dict(running=False)))
        return 0
    if args.action == 'stop':
        return stop_server()
    if args.action == 'restart':
        return restart_server(args)
    return detached_start(args) if args.detach else start(args)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError):
        print('Launcher failed; check local permissions, configuration and connectivity.', file=sys.stderr)
        raise SystemExit(1)

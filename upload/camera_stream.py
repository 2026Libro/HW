"""Single-owner USB camera worker, isolated from HTTP and upload operations."""
from datetime import datetime
import multiprocessing as mp
from multiprocessing import shared_memory
from pathlib import Path
from threading import Condition, Event, Thread
import time

import cv2
import numpy as np

from camera import camera_preview as original

MAX_SHAPE = (1944, 2592, 3)
BUFFER_BYTES = int(np.prod(MAX_SHAPE))


def camera_worker(connection, memory_name, frame_lock, stop, device, metadata=None):
    """Only this process may open/read/configure/release the USB camera."""
    try:
        memory = shared_memory.SharedMemory(name=memory_name, track=False)
    except TypeError:  # Python < 3.13
        memory = shared_memory.SharedMemory(name=memory_name)
    camera = None
    try:
        camera = cv2.VideoCapture()
        if not camera.open(device, cv2.CAP_V4L2):
            raise RuntimeError('Camera open failed')
        frame = original.configure_camera(camera)
        # Fixed full capture resolution throughout the run. Never switch for a snapshot.
        camera.set(cv2.CAP_PROP_FPS, 10)
        next_preview = 0.0
        frame_sequence = 0
        failures = 0
        while not stop.is_set():
            try:
                frame = original.read_frame(camera)
                failures = 0
            except (RuntimeError, cv2.error):
                failures += 1
                if failures >= 3:
                    raise RuntimeError('Repeated camera frame read failure')
                continue
            if frame.nbytes > BUFFER_BYTES or frame.ndim != 3 or frame.shape[2] != 3:
                raise RuntimeError('Unsupported camera frame shape')
            now = time.monotonic()
            captured_at = datetime.now().astimezone().isoformat()
            frame_sequence += 1
            with frame_lock:
                shared = np.ndarray(frame.shape, dtype=np.uint8, buffer=memory.buf)
                np.copyto(shared, frame)
                if metadata is not None:
                    metadata[:] = (frame_sequence, now, time.time(), *frame.shape)
            now = time.monotonic()
            if now < next_preview:
                continue
            # Preview encoding is independent of quality-95 original snapshot encoding.
            height, width = frame.shape[:2]
            preview = cv2.resize(frame, (960, round(height * 960 / width)), interpolation=cv2.INTER_AREA) if width > 960 else frame
            ok, encoded = cv2.imencode('.jpg', preview, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if not ok:
                raise RuntimeError('Preview JPEG encoding failure')
            connection.send(dict(kind='frame', shape=frame.shape, jpeg=encoded.tobytes(), at=now,
                                 captured_at=captured_at))
            next_preview = now + .125  # cap preview at 8 fps, never the original photo resolution
    except (OSError, RuntimeError, cv2.error) as error:
        try:
            connection.send(dict(kind='error', reason=str(error)[:300]))
        except (OSError, EOFError):
            pass
    finally:
        if camera is not None:
            camera.release()
        memory.close()
        connection.close()


class CameraPreview:
    """Thread-compatible preview backed by a watched, replaceable camera process."""
    def __init__(self, device='/dev/video0', stall_timeout=6, restart_delay=.5, worker_target=camera_worker):
        self.device = device
        self.stall_timeout, self.restart_delay = stall_timeout, restart_delay
        self.worker_target = worker_target
        self.condition = Condition()
        self.closed = False
        self.sequence = 0
        self.width, self.height = 2592, 1944
        self.jpeg = b''
        self.last_frame_at = None
        self.last_capture_time = None
        self.restarts = 0
        self.error = 'Camera starting'
        self._stop = Event()
        self._context = mp.get_context('spawn')
        self._memory = None
        self._shape = None
        self._frame_lock = None
        self._worker = None
        self._metadata = None
        self._generation = 0
        self._thread = None

    def start(self, wait=15):
        self._thread = Thread(target=self._supervise, name='camera-supervisor', daemon=True)
        self._thread.start()
        with self.condition:
            self.condition.wait_for(lambda: self.jpeg or self.closed, timeout=wait)
        return self

    @property
    def frame(self):
        return self.snapshot()

    def snapshot(self):
        return self.fresh_snapshot()[0]

    def fresh_snapshot(self, after=None, timeout=2, newer_than=None):
        deadline = time.monotonic() + timeout
        with self.condition:
            while True:
                if self.closed:
                    raise RuntimeError('Camera closed; no fresh frame available')
                if self._memory is not None and self._shape is not None and self.last_frame_at is not None:
                    if not self._frame_lock.acquire(timeout=min(.3, max(0, deadline-time.monotonic()))):
                        raise RuntimeError('Camera frame busy; retry after recovery')
                    try:
                        if self._metadata is not None and self._metadata[0] > 0:
                            seq, at, wall, h, w, c = self._metadata[:]
                            identity = (self._generation, int(seq))
                            shape = (int(h), int(w), int(c))
                            captured_at = datetime.fromtimestamp(wall).astimezone().isoformat()
                        else:  # compatibility for injected diagnostic workers
                            identity = (self._generation, self.sequence)
                            at, shape, captured_at = self.last_frame_at, self._shape, self.last_capture_time
                        if time.monotonic()-at <= 3 and (newer_than is None or at >= newer_than) and (after is None or tuple(after) != identity):
                            frame = np.ndarray(shape, dtype=np.uint8, buffer=self._memory.buf).copy()
                            return frame, dict(sequence=identity, captured_at=captured_at, source='camera', frame_age_seconds=max(0,time.monotonic()-at))
                    finally:
                        self._frame_lock.release()
                remaining = deadline-time.monotonic()
                if remaining <= 0:
                    raise RuntimeError('Camera is recovering; no fresh frame available before deadline')
                self.condition.wait(min(.03, remaining))

    def status(self):
        with self.condition:
            age = None if self.last_frame_at is None else max(0, time.monotonic() - self.last_frame_at)
            return dict(managed=True, available=not self.closed and age is not None and age <= 3,
                        frame_age_seconds=round(age, 3) if age is not None else None,
                        sequence=self.sequence, restarts=self.restarts, error=self.error,
                        worker_pid=self._worker.pid if self._worker else None,
                        width=self.width, height=self.height)

    def _dispose_worker(self):
        worker = self._worker
        if worker is not None:
            if worker.is_alive():
                self._worker_stop.set()
                worker.join(timeout=.5)
            if worker.is_alive():
                worker.terminate()  # only our isolated worker; never touch another camera program
                worker.join(timeout=2)
            if worker.is_alive():
                # A stuck kernel driver must not cause two owners of the same device.
                return False
        with self.condition:
            if worker is not None:
                worker.close()
            self._worker = None
            self._shape = None
            if self._memory is not None:
                self._memory.close()
                self._memory.unlink()
                self._memory = None
        return True

    def _supervise(self):
        try:
            while not self._stop.is_set():
                if not self._dispose_worker():
                    self.error = 'Camera driver still releasing device'
                    self._stop.wait(1)
                    continue
                with self.condition:
                    self._memory = shared_memory.SharedMemory(create=True, size=BUFFER_BYTES)
                    self._frame_lock = self._context.Lock()
                    self._metadata = self._context.Array('d', 6, lock=False)
                    self._generation += 1
                    self._worker_stop = self._context.Event()
                    parent, child = self._context.Pipe(duplex=False)
                    args = (child, self._memory.name, self._frame_lock, self._worker_stop, self.device)
                    if self.worker_target is camera_worker:
                        args += (self._metadata,)
                    self._worker = self._context.Process(target=self.worker_target, args=args, daemon=True)
                    self._worker.start()
                    child.close()
                    self.last_frame_at = None
                started = time.monotonic()
                reason = None
                while not self._stop.is_set():
                    if parent.poll(.2):
                        try:
                            packet = parent.recv()
                        except (EOFError, OSError):
                            reason = 'Camera worker disconnected'
                            break
                        if packet['kind'] == 'error':
                            reason = packet['reason']
                            break
                        with self.condition:
                            self._shape = tuple(packet['shape'])
                            self.height, self.width = self._shape[:2]
                            self.jpeg = packet['jpeg']
                            self.last_frame_at = packet['at']
                            self.last_capture_time = packet['captured_at']
                            self.sequence += 1
                            self.error = None
                            self.condition.notify_all()
                    if not self._worker.is_alive():
                        reason = 'Camera worker exited'
                        break
                    if time.monotonic() - (self.last_frame_at or started) > self.stall_timeout:
                        reason = 'Camera read stalled; replacing worker'
                        break
                parent.close()
                if not self._stop.is_set():
                    with self.condition:
                        self.error = reason or 'Camera recovering'
                        self.last_frame_at = None
                        self.restarts += 1
                        self.condition.notify_all()
                    print('CAMERA_RECOVERY '+str(self.error), flush=True)
                    self._stop.wait(self.restart_delay)
        finally:
            self._dispose_worker()
            with self.condition:
                self.closed = True
                self.condition.notify_all()

    def close(self):
        self._stop.set()
        with self.condition:
            self.closed = True
            self.condition.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=8)

    release = close

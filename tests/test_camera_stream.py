"""Camera worker recovery tests without touching a USB device or external API."""
from datetime import datetime
from multiprocessing import shared_memory
from pathlib import Path
import tempfile
import time
import unittest

import cv2
import numpy as np

from upload.camera_stream import CameraPreview


def synthetic_worker(connection, name, lock, stop, marker):
    memory=shared_memory.SharedMemory(name=name,track=False)
    path=Path(marker)
    first=not path.exists();path.write_text('started')
    frame=np.zeros((48,64,3),np.uint8)
    count=0
    try:
        while not stop.wait(.05):
            if first and count>=4:
                # Equivalent to a blocked camera.read(): no new frame or error packet.
                stop.wait(10)
                continue
            frame[:]=count%255
            with lock:np.copyto(np.ndarray(frame.shape,np.uint8,buffer=memory.buf),frame)
            ok,encoded=cv2.imencode('.jpg',frame)
            connection.send(dict(kind='frame',shape=frame.shape,jpeg=encoded.tobytes(),at=time.monotonic(),captured_at=datetime.now().astimezone().isoformat()))
            count+=1
    finally:memory.close();connection.close()


class CameraRecoveryTests(unittest.TestCase):
    def test_hung_read_recovers_without_closing_preview(self):
        with tempfile.TemporaryDirectory() as directory:
            camera=CameraPreview(str(Path(directory)/'marker'),stall_timeout=2,restart_delay=.05,worker_target=synthetic_worker).start(wait=8)
            try:
                self.assertTrue(camera.status()['available'])
                old=camera.status()['worker_pid'];sequence=camera.sequence
                deadline=time.monotonic()+12
                while time.monotonic()<deadline:
                    status=camera.status()
                    if status['restarts']>=1 and status['available'] and status['worker_pid']!=old:break
                    time.sleep(.1)
                else:self.fail(camera.status())
                self.assertFalse(camera.closed)
                self.assertGreater(camera.sequence,sequence)
                self.assertEqual(camera.snapshot().shape,(48,64,3))
            finally:camera.close()
            self.assertTrue(camera.closed)
            self.assertIsNone(camera._worker)

    def test_stale_photo_is_rejected_instead_of_reusing_frozen_frame(self):
        camera=CameraPreview()
        with self.assertRaisesRegex(RuntimeError,'fresh frame'):camera.snapshot()
        self.assertFalse(camera.status()['available'])
        camera.close()


if __name__=='__main__':unittest.main(verbosity=2)

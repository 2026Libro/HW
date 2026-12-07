import concurrent.futures
from pathlib import Path
import tempfile
import os
import subprocess
import sys
from threading import Thread
import unittest
import cv2
import numpy as np
from upload.client import Client, UploadError, MAX_BYTES
from upload.mock_server import MockServer


class UploadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.image = self.root / 'test.png'
        ok, data = cv2.imencode('.png', np.zeros((16, 16, 3), dtype=np.uint8))
        assert ok
        self.image.write_bytes(data.tobytes())
        self.server = MockServer(('127.0.0.1', 0), 'local-test-key')
        self.thread = Thread(target=self.server.serve_forever)
        self.thread.start()
        self.url = 'http://127.0.0.1:' + str(self.server.server_port)
        self.client = self.make_client()
        self.session = self.client.create_session('R001', 'R-01')['id']

    def make_client(self, **kwargs):
        return Client(self.url, 'local-test-key', self.root / 'ledger.sqlite3', sleep=lambda _: None, **kwargs)

    def send(self, client=None, image_id='IMG-1', slot='R-01-01'):
        return (client or self.client).upload(self.image, self.session, slot, '2026-12-01T15:00:00+09:00', image_id)

    def tearDown(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.tmp.cleanup()

    def test_success_and_persistent_duplicate(self):
        self.assertEqual(self.send()['status'], 'uploaded')
        self.assertEqual(self.send(self.make_client())['status'], 'already_uploaded')
        self.assertEqual(self.server.requests, 1)

    def test_jpeg(self):
        ok, data = cv2.imencode('.jpg', np.zeros((16, 16, 3), dtype=np.uint8))
        self.image.write_bytes(data.tobytes())
        self.assertEqual(self.send()['status'], 'uploaded')

    def test_conflicting_metadata(self):
        self.send()
        with self.assertRaises(UploadError):
            self.send(slot='R-01-02')
        self.assertEqual(self.server.requests, 1)

    def test_concurrent_duplicate(self):
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.send(self.make_client()), range(2)))
        self.assertEqual(sorted(r['status'] for r in results), ['already_uploaded', 'uploaded'])
        self.assertEqual(self.server.requests, 1)

    def test_retry_then_success(self):
        self.server.failures = [503, 429]
        self.assertEqual(self.send()['attempts'], 3)

    def test_retry_exhausted_and_resume(self):
        self.server.failures = [503] * 3
        with self.assertRaises(UploadError):
            self.send()
        self.assertEqual(self.send()['status'], 'uploaded')

    def test_auth_no_retry(self):
        client = Client(self.url, 'wrong-key', self.root / 'other.sqlite3')
        with self.assertRaisesRegex(UploadError, '401'):
            self.send(client)
        self.assertEqual(self.server.requests, 0)

    def test_timeout_after_store_is_idempotent(self):
        self.server.delay_after_store = 0.15
        self.assertEqual(self.send(self.make_client(timeout=0.05))['attempts'], 2)
        self.assertEqual(self.server.db.execute('SELECT COUNT(*) FROM images').fetchone()[0], 1)

    def test_server_duplicate_with_new_ledger(self):
        self.send()
        c = Client(self.url, 'local-test-key', self.root / 'new.sqlite3')
        self.assertEqual(self.send(c)['status'], 'uploaded')
        self.assertEqual(self.server.db.execute('SELECT COUNT(*) FROM images').fetchone()[0], 1)

    def test_server_conflict_with_new_ledger(self):
        self.send()
        c = Client(self.url, 'local-test-key', self.root / 'new.sqlite3')
        with self.assertRaisesRegex(UploadError, '409'):
            self.send(c, slot='R-01-02')

    def test_connection_failure(self):
        import socket
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            url = 'http://127.0.0.1:' + str(sock.getsockname()[1])
            c = Client(url, 'local-test-key', self.root / 'refused.sqlite3', retries=1, sleep=lambda _: None)
            with self.assertRaisesRegex(UploadError, 'Connection failure'):
                self.send(c)

    def test_cli_success_duplicate_and_secret_redaction(self):
        env = dict(os.environ, HW_BACKEND_URL=self.url, HW_API_KEY='local-test-key')
        args = [sys.executable, '-m', 'upload.client', '--ledger', str(self.root / 'cli.sqlite3'),
                'upload', str(self.image), '--scan-session-id', self.session, '--slot-id', 'R-01-01',
                '--captured-at', '2026-12-01T15:00:00+09:00', '--image-id', 'IMG-cli-1']
        for expected in ('uploaded', 'already_uploaded'):
            result = subprocess.run(args, env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(expected, result.stdout)
            self.assertNotIn('local-test-key', result.stdout + result.stderr)
        env['HW_API_KEY'] = 'secret-wrong-key'
        args[args.index('IMG-cli-1')] = 'IMG-cli-2'
        result = subprocess.run(args, env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn('secret-wrong-key', result.stdout + result.stderr)

    def test_size_boundary(self):
        self.image.write_bytes(b'\xff\xd8\xff' + b'0' * (MAX_BYTES - 5) + b'\xff\xd9')
        self.assertEqual(self.send()['status'], 'uploaded')
        self.image.write_bytes(self.image.read_bytes() + b'0')
        with self.assertRaises(ValueError):
            self.send(image_id='IMG-too-large')

    def test_invalid_image_and_timestamp(self):
        for data in (b'', b'not an image'):
            self.image.write_bytes(data)
            with self.assertRaises(ValueError):
                self.send()
        with self.assertRaises(ValueError):
            self.client.upload(self.image, self.session, 'R-01-01', '2026-12-01T00:00:00', 'IMG-id')
        self.assertEqual(self.server.requests, 0)

    def test_remote_blocked_and_key_not_in_ledger(self):
        with self.assertRaises(ValueError):
            Client('http://10.80.211.86:8000', 'key', self.root / 'remote.sqlite3')
        self.send()
        self.assertNotIn(b'local-test-key', (self.root / 'ledger.sqlite3').read_bytes())


if __name__ == '__main__':
    unittest.main()

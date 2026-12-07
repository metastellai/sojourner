import contextlib
import fcntl
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cruzr_pico.recording import capture_profile, rejection_log


class CaptureAdmissionTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'linux', 'requires Linux /proc/locks')
    def test_blocked_start_reports_the_other_process_holding_the_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            activity = root / '.activity.lock'
            code = (
                'import fcntl,sys; '
                'lock=open(sys.argv[1],"a"); fcntl.flock(lock,fcntl.LOCK_EX); '
                'print("ready",flush=True); sys.stdin.read()'
            )
            with subprocess.Popen([sys.executable, '-c', code, str(activity)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True) as holder:
                try:
                    self.assertEqual(holder.stdout.readline().strip(), 'ready')
                    with activity.open('a') as attempt:
                        with self.assertRaises(BlockingIOError):
                            fcntl.flock(attempt, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out):
                        rejection_log.log_start_rejection(root, 'activity_lock', 'busy',
                                                          'pico_b_button', contended_lock=activity.name)
                    event = json.loads(out.getvalue())
                    self.assertEqual(event['code'], 'activity_lock')
                    self.assertEqual(event['trigger'], 'pico_b_button')
                    self.assertEqual(event['pid'], os.getpid())
                    self.assertEqual(event['emitter'], 'recorder')
                    self.assertEqual(event['contended_lock'], activity.name)
                    locked = event['locks'][activity.name]
                    self.assertEqual(locked['state'], 'held_at_snapshot')
                    self.assertEqual(locked['owners'][0]['pid'], holder.pid)
                    self.assertGreater(locked['owners'][0]['start_ticks'], 0)
                    self.assertTrue(locked['owners'][0]['comm'])
                    self.assertEqual(event['locks']['.recorder.lock']['state'], 'missing')
                finally:
                    holder.stdin.close()
                    holder.wait(timeout=5)
            self.assertEqual(rejection_log.lock_owners(root)[activity.name]['state'], 'unheld_at_snapshot')

    def test_proc_unavailable_is_distinguished_from_unheld(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.activity.lock').touch()
            result = rejection_log.lock_owners(root, root / 'missing_proc')
            self.assertEqual(result['.activity.lock']['state'], 'unavailable')

    @patch.dict(sys.modules, {'input_channel': type('InputGuard', (), {
        'guard_status': staticmethod(lambda: {'source_id': 'fixture'}),
    })})
    @patch('subprocess.run')
    def test_mapper_and_config_use_static_reads_of_one_container_identity(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, stdout=(
            '73a0c6e45ebf5eb45e166d2d2d34696de7bb6b41065022842433a2d66d78ebf6  -\n'
            'bb34f54b94c229fb82832cd4ec0c20bb2d469affaf68197f276c6d090c32a0fa  -\n'
        ))
        result = capture_profile.verify_live_pico()
        script = shlex.split(run.call_args.args[0][-1])[-1]
        self.assertIn('docker inspect --type container', script)
        self.assertEqual(script.count('docker cp -L "${container_id}"'), 2)
        self.assertNotIn('docker exec', script)
        self.assertTrue(result['mapper_verified'])
        self.assertFalse(result['runtime_mode_verified'])

    @patch('subprocess.run')
    def test_transport_file_and_digest_errors_are_distinct(self, run):
        for code, message in ((255, 'SSH connection failed'), (1, 'could not be read'),
                              (0, 'identity differs')):
            run.return_value = subprocess.CompletedProcess([], code, stdout='invalid\n')
            with self.subTest(code=code), self.assertRaisesRegex(RuntimeError, message):
                capture_profile.verify_live_pico()
        run.side_effect = subprocess.TimeoutExpired([], 10)
        with self.assertRaisesRegex(RuntimeError, 'timed out'):
            capture_profile.verify_live_pico()


if __name__ == '__main__':
    unittest.main()

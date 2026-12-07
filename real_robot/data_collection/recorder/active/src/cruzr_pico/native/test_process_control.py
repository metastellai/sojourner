"""Linux pidfd checks against harmless subprocesses, never action or motor processes."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from process_control import CODE


@unittest.skipUnless(Path('/proc').exists() and hasattr(os, 'pidfd_open'), 'Linux pidfds required')
class WorkerCleanup(unittest.TestCase):
    def exercise(self, ignore_term):
        with tempfile.TemporaryDirectory(prefix='native_cleanup_fixture_') as directory:
            root = Path(directory)
            script = root/'harmless_worker.py'
            script.write_text('import pathlib,sys,time,signal\n'
                              'if sys.argv[-1]=="ignore":signal.signal(signal.SIGTERM,signal.SIG_IGN)\n'
                              'pathlib.Path(sys.argv[-2]).touch()\ntime.sleep(30)\n')
            args = [sys.executable, str(script), '--session', 'a'*32, '--goal-id', 'b'*32,
                    str(root/'one.ready'), 'ignore' if ignore_term else 'normal']
            target = subprocess.Popen(args)
            args2 = list(args)
            args2[args2.index('--session')+1] = 'c'*32
            args2[-2] = str(root/'two.ready')
            other = subprocess.Popen(args2)
            try:
                deadline = time.monotonic()+3
                while not ((root/'one.ready').exists() and (root/'two.ready').exists()):
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.01)
                result = subprocess.run([sys.executable, '-c', CODE, str(script), 'a'*32, 'b'*32, '1'],
                                        capture_output=True, text=True, timeout=4, check=True)
                value = json.loads(result.stdout)
                target.wait(timeout=1)
                self.assertIsNone(other.poll(), 'another session must remain alive')
                self.assertFalse(value['remaining'])
                self.assertEqual(bool(value['forced']), ignore_term)
            finally:
                for child in (target, other):
                    if child.poll() is None:
                        child.kill()
                    child.wait(timeout=1)

    def test_only_matching_goal_and_session_is_terminated(self):
        self.exercise(False)

    def test_stuck_rpc_worker_is_bounded_without_signalling_other_session(self):
        self.exercise(True)


if __name__ == '__main__':
    unittest.main()

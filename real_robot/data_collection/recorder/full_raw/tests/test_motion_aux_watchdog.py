import os
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest

from cruzr_pico.recording import motion_aux_watchdog as guard


class MotionAuxTests(unittest.TestCase):
    def write_meminfo(self, proc, available, swap):
        (proc / 'meminfo').write_text(f'MemAvailable: {available} kB\nSwapTotal: 2000000 kB\n'
                                     f'SwapFree: {2000000 - swap} kB\n')

    def test_yields_at_admission_budget_before_critical_memory(self):
        with tempfile.TemporaryDirectory() as folder:
            proc = Path(folder)
            project = {'project_swap_kib': guard.MAX_SWAP_USED_KIB}
            meter = lambda **kwargs: project
            self.write_meminfo(proc, guard.MIN_AVAILABLE_KIB, 1_400_000)
            self.assertIsNone(guard.host_pressure(proc, meter))
            self.write_meminfo(proc, guard.MIN_AVAILABLE_KIB - 1, 0)
            self.assertEqual(guard.host_pressure(proc, meter), 'host_memory_headroom')
            self.write_meminfo(proc, 5_000_000, guard.MAX_SWAP_USED_KIB + 1)
            project['project_swap_kib'] += 1
            self.assertEqual(guard.host_pressure(proc, meter), 'project_swap_headroom')
            self.assertEqual(guard.host_pressure(proc), 'project_swap_meter_unavailable')

    def test_meter_requires_trusted_mode_boot_and_timestamp(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            boot = root/'sys/kernel/random/boot_id'
            boot.parent.mkdir(parents=True)
            boot.write_text('current-boot')
            path = root/'sample.json'
            record = {'schema':'cruzr_motion_project_swap_v1','boot_id':'current-boot',
                      'monotonic_ns':time.monotonic_ns(),'project_swap_kib':100,
                      'total_swap_kib':1200000,'vendor_iceoryx_swap_kib':1000000}
            path.write_text(json.dumps(record))
            path.chmod(0o644)
            load = lambda: guard.project_swap_meter(path,root,owner=os.getuid())
            self.assertEqual(load(),record)
            for field, bad in [('boot_id','previous'),('monotonic_ns',time.monotonic_ns()-16_000_000_000),
                               ('project_swap_kib',-1)]:
                path.write_text(json.dumps({**record,field:bad}))
                with self.assertRaises(ValueError):
                    load()
            path.write_text(json.dumps(record))
            path.chmod(0o666)
            with self.assertRaises(ValueError):
                load()

    def test_owned_budget_and_expired_lease(self):
        with tempfile.TemporaryDirectory() as folder:
            proc = Path(folder)
            self.write_meminfo(proc, 5_000_000, 0)
            worker = proc / '123'
            worker.mkdir()
            (worker / 'status').write_text('VmRSS: 50000 kB\nVmSwap: 20000 kB\n')
            args = SimpleNamespace(lifetime=60, lease=None, ready_executable=None, rss_mib=64)
            self.assertEqual(guard.check_child(123, args, time.monotonic(), None, proc),
                             'resident_plus_swap_budget')
            self.assertEqual(guard.check_child(123, args, time.monotonic()-61, None, proc), 'lifetime')
            args.lease = str(proc / 'missing-lease.json')
            self.assertEqual(guard.check_child(123, args, time.monotonic(), 'test', proc),
                             'supervisor_lease_expired')

    @unittest.skipUnless(sys.platform == 'linux', 'Linux process guardian')
    def test_hung_child_is_reaped_at_deadline(self):
        # Mock only environmental pressure to keep the fixture isolated from the host's load.
        launch = ('import sys;from cruzr_pico.recording import motion_aux_watchdog as g;'
                  'g.host_pressure=lambda *a:None;sys.exit(g.main())')
        command = [sys.executable, '-c', launch, '--rss-mib', '64', '--address-mib', '128',
                   '--lifetime', '1', '--', sys.executable, '-c',
                   'import os,time; print(os.getpid(),flush=True); time.sleep(30)']
        result = subprocess.run(command, text=True, capture_output=True, timeout=5,
                                env={**os.environ, 'PYTHONPATH': str(Path(guard.__file__).parents[2])})
        self.assertEqual(result.returncode, 75, result.stderr)
        self.assertIn('"reason": "lifetime"', result.stderr)
        self.assertFalse(Path('/proc', result.stdout.strip()).exists())

    @unittest.skipUnless(sys.platform == 'linux', 'Linux process guardian')
    def test_killed_watchdog_leaves_no_running_worker(self):
        launch = ('import sys;from cruzr_pico.recording import motion_aux_watchdog as g;'
                  'g.host_pressure=lambda *a:None;sys.exit(g.main())')
        command = [sys.executable, '-c', launch, '--rss-mib', '64', '--address-mib', '128',
                   '--lifetime', '30', '--', sys.executable, '-c',
                   'import os,time; print(os.getpid(),flush=True); time.sleep(30)']
        with subprocess.Popen(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env={**os.environ, 'PYTHONPATH': str(Path(guard.__file__).parents[2])}) as process:
            import select
            self.assertTrue(select.select([process.stdout], [], [], 4)[0])
            pid = int(process.stdout.readline())
            process.kill()
            process.communicate(timeout=4)
            status = Path('/proc', str(pid), 'stat')
            self.assertTrue(not status.exists() or status.read_text().rsplit(')', 1)[1].split()[0] == 'Z')


if __name__ == '__main__':
    unittest.main()

import importlib.util
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('recording_mode', Path(__file__).resolve().parents[1]/'scripts/recording_mode.py')
mode = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mode)


class RecordingModeTest(unittest.TestCase):
    def test_failed_new_start_restores_preview_without_restarting_diagnostic_blackbox(self):
        calls = []
        profile = SimpleNamespace(verify_live_pico=lambda: {})
        with patch.object(mode, 'pinned_release', return_value=Path('/tmp/fixed-release')), \
             patch.object(mode.shutil, 'disk_usage', return_value=SimpleNamespace(free=40*1024**3)), \
             patch.dict(mode.sys.modules, {'capture_profile': profile}), \
             patch.object(mode, 'ensure_idle'), patch.object(mode, 'ensure_factory_b_retired'), patch.object(mode, 'install_units'), \
             patch.object(mode, 'active', side_effect=lambda unit: unit in (mode.OLD,mode.PREVIEW)), \
             patch.object(mode, 'wait_recorder', side_effect=RuntimeError('test startup failure')), \
             patch.object(mode, 'systemctl', side_effect=lambda *args, **kwargs: calls.append(args)):
            with self.assertRaises(RuntimeError):
                mode.switch_new()
        self.assertIn(('stop', mode.WEB, mode.NEW), calls)
        self.assertNotIn(('start', mode.OLD), calls)
        self.assertNotIn(('stop', mode.OLD), calls)
        self.assertIn(('start', mode.PREVIEW), calls)

    def test_active_writer_and_stale_status_are_never_stopped(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(mode, 'active', return_value=True):
            root = Path(folder)
            for extra in [{'recording': True}, {'recording': False, 'phase': 'saving'},
                          {'recording': False, 'updated_wall_ns': 1}]:
                status = {'updated_wall_ns': time.time_ns(), **extra}
                (root/'status.json').write_text(json.dumps(status))
                with self.assertRaises(RuntimeError):
                    mode.ensure_idle(mode.NEW, root)
            (root/'status.json').write_text(json.dumps({'updated_wall_ns': time.time_ns(), 'recording': False}))
            mode.ensure_idle(mode.NEW, root)

    def test_retired_factory_entry_cannot_restart_any_service(self):
        with patch.object(mode, 'systemctl') as ctl:
            with self.assertRaisesRegex(RuntimeError, '退役'):
                mode.switch_old()
            ctl.assert_not_called()

    def test_unavailable_or_enabled_factory_entry_refuses_new_recorder(self):
        for output in ('ActiveState=active\nMainPID=123\nUnitFileState=enabled\n', '',
                       'ActiveState=inactive\n', 'ActiveState=failed\nSubState=failed\nMainPID=0\nUnitFileState=enabled\n'):
            with self.subTest(output=output), patch.object(mode.subprocess, 'run', return_value=SimpleNamespace(stdout=output,returncode=0)):
                with self.assertRaises(RuntimeError):
                    mode.ensure_factory_b_retired()
        for active,sub in [('inactive','dead'),('failed','failed')]:
            output=f'ActiveState={active}\nSubState={sub}\nMainPID=0\nUnitFileState=disabled\n'
            with patch.object(mode.subprocess, 'run', return_value=SimpleNamespace(stdout=output,returncode=0)):
                mode.ensure_factory_b_retired()

    def test_recording_blocks_switch_before_any_stop(self):
        with patch.object(mode, 'ensure_idle', side_effect=RuntimeError('recording')), patch.object(mode, 'systemctl') as ctl:
            with self.assertRaises(RuntimeError):
                mode.switch_old()
            ctl.assert_not_called()


if __name__ == '__main__':
    unittest.main()

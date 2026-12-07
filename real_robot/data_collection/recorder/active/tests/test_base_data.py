from copy import deepcopy
import json
import shlex
import subprocess
from types import SimpleNamespace as N
import unittest
from unittest.mock import Mock, patch
from cruzr_pico import base_data
from cruzr_pico.base_data import WHEELS, wheel_commands, wheel_feedback, validate_profile


def profile():
    return {'schema':'cruzr_native_base_data_v1','joint_control_mode':'velocity',
        'wheels':[dict(joint=j,actuator=a,reduction=r) for j,a,r in WHEELS],
        'controller':{'type':'chassis_controllers::TwoWheelDiff','state':'running',
            'claimed_resources':[{'resources':[j for j,_,_ in WHEELS]}]}}


class BaseDataTests(unittest.TestCase):
    def message(self):
        return N(act_item=[N(name=a,type='cruzr_s2_wheel',control_mode=1,error_code=0,
                            cmd_vel=v,velocity=99.) for (_,a,_),v in zip(WHEELS,[1.2,-.4])])

    def test_uses_actual_commands_with_factory_right_sign_not_measured_velocity(self):
        self.assertEqual(wheel_commands(self.message(),profile()),[1.2,.4])

    def test_real_zero_command_is_preserved(self):
        msg=self.message()
        for m in msg.act_item:m.cmd_vel=0.
        self.assertEqual(wheel_commands(msg,profile()),[0.,0.])

    def test_measured_state_is_not_command_and_uses_same_wheel_frame(self):
        msg=self.message()
        self.assertEqual(wheel_feedback(msg,profile()),[99.,-99.])
        self.assertNotEqual(wheel_feedback(msg,profile()),wheel_commands(msg,profile()))
        msg.act_item[1].velocity=float('nan')
        with self.assertRaises(ValueError):wheel_feedback(msg,profile())

    def test_missing_wheel_is_not_filled_zero(self):
        msg=self.message();msg.act_item.pop()
        with self.assertRaisesRegex(ValueError,'Missing commanded wheel'):wheel_commands(msg,profile())

    def test_wrong_mode_error_and_nonfinite_rejected(self):
        for field,value in [('control_mode',2),('error_code',3),('cmd_vel',float('nan'))]:
            msg=self.message();setattr(msg.act_item[0],field,value)
            with self.assertRaises(ValueError):wheel_commands(msg,profile())

    def test_config_controller_or_resource_change_rejected(self):
        for edit in (lambda p:p['wheels'][1].update(reduction=1.),
                     lambda p:p['controller'].update(state='stopped'),
                     lambda p:p['controller'].update(type='sdk_controller::StandardSdkController'),
                     lambda p:p['controller'].update(claimed_resources=[])):
            p=deepcopy(profile());edit(p)
            with self.assertRaises(ValueError):validate_profile(p)

    def test_native_query_is_one_shot_and_has_an_owner_pipe(self):
        argv = base_data.native_profile_command()
        self.assertIn('StrictHostKeyChecking=yes', argv)
        remote = shlex.split(argv[-1])
        self.assertEqual(remote[:9], ['docker', 'exec', '-i', 'walker-motion.hw-1',
                                     'timeout', '--signal=TERM', '10s', 'bash', '-lc'])
        source = base_data.REMOTE_PROFILE
        self.assertLess(source.index('require_headroom()'), source.index('import rosa'))
        self.assertIn('os.read(0, 1)', source)
        self.assertIn('rosa.shutdown()', source)
        self.assertNotIn('call_sync', source)
        self.assertNotIn('--stream', argv[-1])
        self.assertNotIn('--kill-after', argv[-1])
        compile(source, '<native_profile>', 'exec')

    def test_fresh_query_runs_once_and_rejects_duplicate_replies(self):
        line = 'CRUZR_BASE_PROFILE=' + json.dumps(profile()) + '\n'
        worker = Mock(returncode=0)

        def start(*args, **kwargs):
            self.assertEqual(kwargs['stdin'], subprocess.PIPE)
            kwargs['stdout'].write(line.encode())
            return worker

        with patch.object(base_data.subprocess, 'Popen', side_effect=start) as launch:
            self.assertEqual(base_data.capture_native_profile(), profile())
            launch.assert_called_once()
            worker.wait.assert_called_once_with(timeout=14)
            worker.stdin.close.assert_called_once()
            line *= 2
            with self.assertRaisesRegex(ValueError, 'unique native base profile'):
                base_data.capture_native_profile()

    def test_timeout_closes_owner_without_retry_or_kill(self):
        worker = Mock()
        worker.wait.side_effect = [
            subprocess.TimeoutExpired(['inline payload'], 14), 143
        ]
        with patch.object(base_data.subprocess, 'Popen', return_value=worker) as launch:
            with self.assertRaisesRegex(RuntimeError, '^Read-only native base identity query timed out$'):
                base_data.capture_native_profile()
            launch.assert_called_once()
            worker.stdin.close.assert_called()
            worker.terminate.assert_not_called()
            worker.kill.assert_not_called()


if __name__=='__main__':unittest.main()

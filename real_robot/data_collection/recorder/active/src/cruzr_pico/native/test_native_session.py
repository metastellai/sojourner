import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import native_session as api


class NativeOwnership(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root/'execution_policy.json').write_text(json.dumps({
            'controller': 'manipulation_controller', 'sdk_execution_explicitly_enabled': False,
            'automatic_controller_switch': False, 'sdk_fallback': False}))
        self.status = self.root / 'status.json'
        self.owner = self.root / 'owner.json'
        self.now = 10_000_000_000
        self.value = {'ready': True, 'native_controller_ownership_verified': True, 'monotonic_ns': self.now, 'sdk_publishers': 0,
                      'controllers': {'manipulation_controller': 'running', 'sdk_controller': 'stopped'},
                      'input_ready': True, 'grips_released': True}
        self.status.write_text(json.dumps(self.value))
        self.patches = [patch.object(api, 'ROOT', self.root), patch.object(api, 'STATUS', self.status),
                        patch.object(api, 'OWNER', self.owner),
                        patch.object(api.time, 'monotonic_ns', lambda: self.now)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def test_start_confirms_native_controller_without_switching(self):
        r = api.execute('start')
        self.assertTrue(r['ready'])
        self.assertEqual(r['controller'], 'manipulation_controller')
        self.assertEqual(r['controller_switches'], 0)
        self.assertEqual(r['joint_commands_sent'], 0)

    def test_invalid_policy_blocks_start_and_renewal_but_allows_stop(self):
        session = api.execute('start')['session']
        before = self.owner.read_bytes()
        for content in ['{', '{}', json.dumps({'controller':'sdk_controller'})]:
            (self.root/'execution_policy.json').write_text(content)
            for operation in ('start', 'heartbeat', 'enable'):
                with self.assertRaisesRegex(RuntimeError, 'policy'):
                    api.execute(operation, session if operation != 'start' else None)
                self.assertEqual(self.owner.read_bytes(), before)
        self.assertFalse(api.execute('status')['ready'])
        self.assertTrue(api.execute('stop', session)['stopped'])

    def test_unverified_plugin_identity_blocks_input(self):
        self.value['native_controller_ownership_verified'] = False
        self.status.write_text(json.dumps(self.value))
        with self.assertRaisesRegex(RuntimeError, 'ready'):
            api.execute('start')
        self.assertFalse(self.owner.exists())

    def test_second_start_cannot_adopt_owner(self):
        first = api.execute('start')
        before = self.owner.read_bytes()
        with self.assertRaisesRegex(RuntimeError, 'Another'):
            api.execute('start')
        self.assertEqual(self.owner.read_bytes(), before)
        api.execute('stop', first['session'])
        self.assertNotEqual(api.execute('start')['session'], first['session'])

    def test_readonly_status_does_not_extend_owner(self):
        api.execute('start')
        before = self.owner.read_bytes()
        self.now += 100_000_000
        api.execute('status')
        self.assertEqual(before, self.owner.read_bytes())

    def test_other_session_cannot_stop_or_renew(self):
        api.execute('start')
        before = self.owner.read_bytes()
        for op in ['stop', 'heartbeat', 'enable']:
            with self.assertRaises(RuntimeError):
                api.execute(op, 'b' * 32)
        self.assertEqual(before, self.owner.read_bytes())

    def test_stale_monitor_and_sdk_owner_are_rejected(self):
        for change in [{'monotonic_ns': self.now - 2_000_000_000}, {'sdk_publishers': 1},
                       {'controllers': {'manipulation_controller': 'stopped', 'sdk_controller': 'running'}}]:
            self.status.write_text(json.dumps({**self.value, **change}))
            with self.assertRaises(RuntimeError):
                api.execute('start')
            self.assertFalse(self.owner.exists())

    def test_input_enable_waits_for_live_input_and_release(self):
        session = api.execute('start')['session']
        for change in [{'input_ready': False}, {'grips_released': False}]:
            self.status.write_text(json.dumps({**self.value, **change}))
            self.assertFalse(api.execute('enable', session)['motion_enabled'])

    def test_expired_owner_requires_restart(self):
        session = api.execute('start')['session']
        self.now += api.TTL_NS
        self.status.write_text(json.dumps({**self.value, 'monotonic_ns': self.now}))
        with self.assertRaises(RuntimeError):
            api.execute('heartbeat', session)
        self.assertNotEqual(api.execute('start')['session'], session)

    def test_health_loss_still_allows_matching_stop(self):
        session = api.execute('start')['session']
        self.status.unlink()
        with self.assertRaises(RuntimeError):
            api.execute('heartbeat', session)
        self.assertTrue(api.execute('stop', session)['stopped'])

    def test_unresolved_action_blocks_teleop_even_after_owner_expiry(self):
        (self.root/'native_action_pending.json').write_text(json.dumps({'session': 'a'*32}))
        with self.assertRaisesRegex(RuntimeError, 'unresolved'):
            api.execute('start')

    def test_action_sources_are_not_admitted_before_native_acceptance(self):
        for mode in ('replay', 'pi05'):
            with self.assertRaisesRegex(RuntimeError, 'acceptance'):
                api.execute('start', mode=mode)
        self.assertFalse(self.owner.exists())

    def test_stop_of_pending_action_requests_cancellation_without_releasing_source(self):
        (self.root/'motion_contract.json').write_text(json.dumps({'live_action_execution_accepted': True}))
        session = api.execute('start', mode='replay')['session']
        (self.root/'native_action_pending.json').write_text(json.dumps({'session': session}))
        result = api.execute('stop', session)
        self.assertFalse(result['stopped'])
        self.assertTrue(result['stopping'])
        self.assertTrue(json.loads(self.owner.read_text())['stop_requested'])
        self.now += api.TTL_NS
        with self.assertRaisesRegex(RuntimeError, 'unresolved'):
            api.execute('start')


if __name__ == '__main__':
    unittest.main()

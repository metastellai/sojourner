import copy
import json
import tempfile
import unittest
from pathlib import Path
from trajectory import MODEL, ARMS, BODY, build_plan, replay_records, policy_chunk, validate_plan
from execution_observation import Observation, GROUPS
from action_state import mark, resolve
from export_records import merge


class Plans(unittest.TestCase):
    def setUp(self):
        self.c = json.loads(Path(__file__).with_name('motion_contract.json').read_text())
        self.q = {n: 0. for n in ARMS}
        self.q.update(self.c['body_reference'])
        self.end = {**self.q, ARMS[0]: .01}

    def test_replay_preserves_original_intervals_and_no_body_goal(self):
        rows = [{'timestamp_ns': 10**9, 'model_sha256': MODEL, 'units': 'rad', 'positions': self.q},
                {'timestamp_ns': 1_100_000_000, 'model_sha256': MODEL, 'units': 'rad', 'positions': self.end}]
        p = replay_records(rows, self.q, self.c)
        self.assertEqual(p['times_s'], [0., .1])
        self.assertEqual(p['action_endpoint'], '/mc/action/outline_sdk_play')
        self.assertEqual(len(p['motion_data']['left_arm'][0]['q']), 7)
        self.assertEqual(p['motion_data']['left_arm'][-1]['t'], .1)
        self.assertNotIn('head', p['motion_data'])
        self.assertEqual(p['arguments']['loop_num'], 1)
        self.assertEqual(validate_plan(p, self.c), p)

    def test_wrong_start_rejected_without_preparation_or_rebasing(self):
        with self.assertRaisesRegex(ValueError, 'First recorded target'):
            build_plan([self.end, self.q], [0, .1], self.q, self.c)

    def test_limits_and_velocity_and_nonfinite_values_rejected(self):
        for q, dt in [({**self.q, ARMS[0]: 5.}, 1.), (self.end, .00001),
                      ({**self.q, ARMS[0]: float('nan')}, .1)]:
            with self.assertRaises(ValueError):
                build_plan([self.q, q], [0, dt], self.q, self.c)

    def test_time_order_duplicate_negative_and_unbounded_rejected(self):
        for times in [[1, 2], [0, 0], [0, -1], [0, 181], [0, float('nan')]]:
            with self.assertRaises(ValueError):
                build_plan([self.q, self.end], times, self.q, self.c)

    def test_no_silent_body_or_gripper_action_drop(self):
        for q in [{**self.end, 'left_gripper': .01}, {**self.end, BODY[0]: .1}]:
            with self.assertRaises(ValueError):
                build_plan([self.q, q], [0, .1], self.q, self.c)

    def test_policy_reorders_explicit_names_and_anchors_to_command(self):
        names = list(reversed(ARMS))
        req = {'model_sha256': MODEL, 'action_schema': {'names': names,
               'encoding': 'absolute_joint_positions', 'units': 'rad', 'normalized': False, 'period_s': .1},
               'actions': [[self.end[n] for n in names]], 'checkpoint_id': 'test', 'observation_id': 'frame1'}
        p = policy_chunk(req, self.q, self.c)
        self.assertEqual(p['initial_command'][ARMS[0]], 0.)
        self.assertEqual(p['final_command'][ARMS[0]], .01)
        self.assertEqual(p['times_s'], [0, .1])

    def test_policy_unknown_encoding_and_duplicate_names_rejected(self):
        req = {'model_sha256': MODEL, 'action_schema': {'names': list(ARMS),
               'encoding': 'delta', 'units': 'rad', 'normalized': False, 'period_s': .1},
               'checkpoint_id': 'test', 'observation_id': 'frame1', 'actions': [[0.]*14]}
        with self.assertRaises(ValueError):
            policy_chunk(req, self.q, self.c)
        req['action_schema']['encoding'] = 'absolute_joint_positions'
        req['action_schema']['names'][0] = req['action_schema']['names'][1]
        with self.assertRaises(ValueError):
            policy_chunk(req, self.q, self.c)

    def test_tampered_wire_payload_and_digest_rejected(self):
        p = build_plan([self.q, self.end], [0, .1], self.q, self.c)
        a, b = copy.deepcopy(p), copy.deepcopy(p)
        a['motion_data']['lifter'] = [{'t': 0, 'q': [0, 0, 0]}]
        b['sha256'] = '0'*64
        for q in (a, b):
            with self.assertRaises(ValueError):
                validate_plan(q, self.c)


class Snapshots(unittest.TestCase):
    def setUp(self):
        self.c = json.loads(Path(__file__).with_name('motion_contract.json').read_text())
        self.o = Observation()
        self.now = 10**9
        self.q = {**{n: 0. for n in ARMS}, **self.c['body_reference']}
        for group, names in GROUPS.items():
            self.o.command(group, names, [self.q[n] for n in names], [2]*len(names), self.now, self.now, self.now)
        self.o.feedback(list(self.q), list(self.q.values()), self.now, self.now, self.now)
        motors = [n.removesuffix('_joint')+'_motor' for n in self.q]
        self.o.actuator(motors, [0.]*20, [0]*20, self.now, self.now, self.now)
        self.o.goals = {}

    def snap(self, advance=0, writers=1):
        return self.o.snapshot(self.now+advance, self.now+advance, writers, self.c)

    def test_snapshot_uses_command_not_measured_reference(self):
        self.o.measured['q'][ARMS[0]] += .004
        p = self.snap()
        self.assertTrue(p['ready'])
        self.assertEqual(p['q_command'][ARMS[0]], 0.)
        self.assertEqual(p['q_measured'][ARMS[0]], .004)

    def test_duplicate_or_stale_feedback_cannot_refresh_snapshot(self):
        self.assertFalse(self.o.feedback(list(self.q), list(self.q.values()), self.now,
                                        self.now+140_000_000, self.now+140_000_000))
        self.assertFalse(self.snap(151_000_000)['ready'])

    def test_reordered_command_cannot_invalidate_newer_valid_cache(self):
        names = GROUPS['left_arm']
        self.assertFalse(self.o.command('left_arm', names, [0.]*7, [1]*7,
                                        self.now-1, self.now+1, self.now+1))
        self.assertTrue(self.snap()['ready'])

    def test_body_command_change_or_wrong_modes_or_missing_server_rejected(self):
        self.assertFalse(self.snap(writers=0)['ready'])
        self.o.commands['head']['q'][BODY[0]] += .001
        self.assertFalse(self.snap()['ready'])
        names = GROUPS['left_arm']
        self.assertFalse(self.o.command('left_arm', names, [0.]*7, [1]*7,
                                        self.now+1, self.now+1, self.now+1))
        self.assertNotIn('left_arm', self.o.commands)

    def test_grip_targets_come_only_from_published_commands_not_object_contact_state(self):
        from native_gripper_codec import decode_frame
        profile = decode_frame([0,0,0,0,0,.02,.05,1.,.2])
        state = {'init_state':0,'homed':0,'error_code':0,'grip_state':0,'pos':.015,'vel':0.,'cur':.1}
        for side in ('left_gripper','right_gripper'):
            self.o.grip_state(side,state,self.now,self.now,self.now)
        self.assertFalse(self.snap()['gripper_ready'])
        self.assertTrue(self.snap()['ready'])
        for side in ('left_gripper','right_gripper'):
            self.o.grip_command(side,profile,self.now,self.now,self.now)
        snapshot = self.snap()
        self.assertTrue(snapshot['gripper_ready'])
        self.assertEqual(snapshot['q_gripper_command']['left_gripper'],.02)
        self.assertEqual(snapshot['gripper_feedback']['left_gripper']['pos'],.015)

    def test_grip_fault_duplicate_and_stale_reference_do_not_block_arm_only_observation(self):
        from native_gripper_codec import decode_frame
        profile = decode_frame([0,0,0,0,0,.02,.05,1.,.2])
        for side in ('left_gripper','right_gripper'):
            self.o.grip_command(side,profile,self.now,self.now,self.now)
            self.o.grip_state(side,{'init_state':0,'homed':0,'error_code':0,'pos':.02,'vel':0.,'cur':.1},
                              self.now,self.now,self.now)
        self.assertFalse(self.o.grip_command('left_gripper',profile,self.now,self.now+140_000_000,self.now+140_000_000))
        self.assertFalse(self.snap(151_000_000)['gripper_ready'])
        self.o.grip_state('left_gripper',{'init_state':0,'homed':0,'error_code':1,'pos':.02,'vel':0.,'cur':.1},
                          self.now+1,self.now+1,self.now+1)
        self.assertFalse(self.snap()['gripper_ready'])
        self.assertTrue(self.snap()['ready'])

    def test_motor_fault_or_nonfinite_current_prevents_readiness(self):
        motors = [n.removesuffix('_joint')+'_motor' for n in self.q]
        errors = [1]+[0]*19
        self.assertFalse(self.o.actuator(motors, [0.]*20, errors, self.now+1, self.now+1, self.now+1))
        self.assertFalse(self.snap()['ready'])
        self.assertFalse(self.o.actuator(motors, [float('nan')]+[0.]*19, [0]*20,
                                         self.now+2, self.now+2, self.now+2))


class PersistentOutcome(unittest.TestCase):
    def test_cancel_ack_and_client_exit_never_clear_uncertainty(self):
        with tempfile.TemporaryDirectory() as d:
            intent = mark(d, 'a'*32, 'b'*32, 'c'*64)
            event = {'event': 'cancel_requested', 'goal_id': 'b'*32, 'session': 'a'*32}
            self.assertFalse(resolve(d, intent, [event], True))
            event.update(event='terminal_result', status=5)
            self.assertFalse(resolve(d, intent, [event], True))
            event['hold_verified'] = True
            self.assertFalse(resolve(d, intent, [event], False))
            self.assertTrue(resolve(d, intent, [event], True))

    def test_other_goal_or_session_cannot_clear_pending(self):
        with tempfile.TemporaryDirectory() as d:
            intent = mark(d, 'a'*32, 'b'*32, 'c'*64)
            event = {'event': 'terminal_result', 'status': 4, 'hold_verified': True,
                     'goal_id': 'd'*32, 'session': 'a'*32}
            self.assertFalse(resolve(d, intent, [event], True))
            with self.assertRaises(RuntimeError):
                mark(d, 'x'*32, 'y'*32, 'z'*64)


class OriginalRecordMerge(unittest.TestCase):
    def events(self):
        return [{'timestamp_ns': 10**9+t, 'side': side, 'positions': {n: 0. for n in names}}
                for t in (0, 2_000_000) for side, names in [('left', ARMS[:7]), ('right', ARMS[7:])]]

    def test_same_stamp_component_events_form_one_causal_record(self):
        result = merge(self.events())
        self.assertEqual([r['timestamp_ns'] for r in result], [10**9, 1_002_000_000])
        self.assertEqual(set(result[0]['positions']), set(ARMS))
        self.assertEqual(result[0]['units'], 'rad')

    def test_missing_frames_are_not_filled(self):
        events = self.events()
        for e in events[2:]:
            e['timestamp_ns'] += 50_000_000
        with self.assertRaisesRegex(ValueError, 'gap'):
            merge(events)

    def test_conflicting_duplicates_are_not_silently_selected(self):
        events = self.events()
        bad = copy.deepcopy(events[0])
        bad['positions'][ARMS[0]] = .01
        events.insert(1, bad)
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            merge(events)


if __name__ == '__main__':
    unittest.main()


class PartialGoalObservationTests(unittest.TestCase):
    def test_unknown_player_does_not_hide_existing_native_task(self):
        from execution_observation import known_goals
        self.assertEqual(known_goals({'arm': {'existing': 2}, 'player': None}), {'existing': 2})
        self.assertIsNone(known_goals({'arm': None, 'player': None}))

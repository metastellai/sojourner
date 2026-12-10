"""Read-only native command/feedback snapshot, deliberately separate from measured references."""
import math
from trajectory import MODEL, ARMS, BODY

GROUPS = {'left_arm': ARMS[:7], 'right_arm': ARMS[7:], 'head': BODY[:2],
          'waist': BODY[2:3], 'lifter': BODY[3:]}


class Observation:
    def __init__(self):
        self.commands = {}
        self.measured = None
        self.motors = None
        self.goals = None
        self.grip_commands = {}
        self.grip_states = {}

    def grip_command(self, side, command, source_ns, received_ns, wall_ns):
        from native_gripper_codec import position_command, decode_frame
        old = self.grip_commands.get(side)
        if old and source_ns <= old['source_ns']:
            return False
        try:
            command = decode_frame(position_command(command['pos'], command))
        except (KeyError, TypeError, ValueError):
            self.grip_commands.pop(side, None)
            return False
        if source_ns <= 0 or not -50_000_000 <= wall_ns-source_ns <= 150_000_000:
            self.grip_commands.pop(side, None)
            return False
        self.grip_commands[side] = {'command': command, 'source_ns': source_ns, 'received_ns': received_ns}
        return True

    def grip_state(self, side, state, source_ns, received_ns, wall_ns):
        old = self.grip_states.get(side)
        if old and source_ns <= old['source_ns']:
            return False
        if (source_ns <= 0 or not -50_000_000 <= wall_ns-source_ns <= 150_000_000
                or state.get('error_code') != 0
                or any(not isinstance(state.get(k), (int,float)) or not math.isfinite(state[k])
                       for k in ('pos','vel','cur'))):
            self.grip_states.pop(side, None)
            return False
        self.grip_states[side] = {'state': dict(state), 'source_ns': source_ns, 'received_ns': received_ns}
        return True

    def command(self, group, names, positions, modes, source_ns, received_ns, wall_ns):
        old = self.commands.get(group)
        if old and source_ns <= old['source_ns']:
            return False
        if (source_ns <= 0 or not -50_000_000 <= wall_ns-source_ns <= 150_000_000
                or len(set(names)) != len(names) or set(names) != set(GROUPS[group])
                or len(positions) != len(names) or len(modes) != len(names)
                or any(m != 2 for m in modes)
                or any(not math.isfinite(v) for v in positions)):
            self.commands.pop(group, None)
            return False
        self.commands[group] = {'q': dict(zip(names, positions)), 'source_ns': source_ns,
                                'received_ns': received_ns}
        return True

    def feedback(self, names, positions, source_ns, received_ns, wall_ns):
        if self.measured and source_ns <= self.measured['source_ns']:
            return False
        if (len(names) != len(positions) or len(set(names)) != len(names)
                or not set(ARMS+BODY) <= set(names)
                or not -50_000_000 <= wall_ns-source_ns <= 150_000_000 or source_ns <= 0
                or any(not math.isfinite(v) for v in positions)):
            self.measured = None
            return False
        self.measured = {'q': dict(zip(names, positions)), 'source_ns': source_ns,
                         'received_ns': received_ns}
        return True

    def snapshot(self, now_ns, wall_ns, goal_publishers, contract):
        rows = list(self.commands.values())
        ready = (set(self.commands) == set(GROUPS) and self.measured is not None and self.motors is not None
                 and self.goals is not None and goal_publishers == 1)
        ready = bool(ready and all(0 <= now_ns-r['received_ns'] < 150_000_000
                     and -50_000_000 <= wall_ns-r['source_ns'] < 150_000_000
                     for r in rows+[self.measured, self.motors]))
        q = {n: v for row in rows for n, v in row['q'].items()}
        measured = self.measured['q'] if self.measured else {}
        body_unchanged = all(n in q and abs(q[n]-v) <= 1e-6
                             for n, v in contract['body_reference'].items())
        whole = contract.get('schema') == 'cruzr_fullbody_contract_v1'
        tracking = max((abs(q[n]-measured[n]) for n in (ARMS+BODY if whole else ARMS) if n in q and n in measured), default=1e9)
        active = [] if self.goals is None else [goal for goal, state in self.goals.items() if state in (1, 2, 3)]
        sides = {'left_gripper', 'right_gripper'}
        grip_ready = set(self.grip_commands) == set(self.grip_states) == sides
        grip_ready = grip_ready and all(0 <= now_ns-r['received_ns'] < 150_000_000
            and -50_000_000 <= wall_ns-r['source_ns'] < 150_000_000
            for r in [*self.grip_commands.values(), *self.grip_states.values()])
        return {'gripper_ready': bool(grip_ready),
                'gripper_reference_source': 'published native GripCmd; never measured state',
                'q_gripper_command': {n:r['command']['pos'] for n,r in self.grip_commands.items()},
                'gripper_commands': {n:r['command'] for n,r in self.grip_commands.items()},
                'gripper_feedback': {n:r['state'] for n,r in self.grip_states.items()},
                'schema': 'cruzr_native_execution_snapshot_v1', 'model_sha256': MODEL,
                'monotonic_ns': now_ns, 'wall_ns': wall_ns,
                'ready': bool(ready and (whole or body_unchanged) and tracking <= contract['max_tracking_error_rad']),
                'q_command': q, 'q_measured': measured,
                'body_reference_unchanged': body_unchanged, 'tracking_error_rad': tracking,
                'active_goal_ids': active, 'goal_publishers': goal_publishers,
                'goal_status_observed': self.goals is not None,
                'motor_errors': None if self.motors is None else self.motors['errors'],
                'motor_current_a': None if self.motors is None else self.motors['currents'],
                'command_sources': {k: v['source_ns'] for k, v in self.commands.items()},
                'reference_source': 'published native command; never encoder reseeding'}

    def actuator(self, names, currents, errors, source_ns, received_ns, wall_ns):
        if self.motors and source_ns <= self.motors['source_ns']:
            return False
        expected = {n.removesuffix('_joint')+'_motor' for n in ARMS+BODY}
        values = {n: (current, error) for n, current, error in zip(names, currents, errors) if n in expected}
        valid = (len(names) == len(set(names)) == len(currents) == len(errors)
                 and set(values) == expected and source_ns > 0
                 and -50_000_000 <= wall_ns-source_ns <= 150_000_000
                 and all(math.isfinite(v[0]) and v[1] == 0 for v in values.values()))
        if not valid:
            self.motors = None
            return False
        self.motors = {'received_ns': received_ns, 'source_ns': source_ns,
                       'errors': {n: v[1] for n, v in values.items()},
                       'currents': {n: v[0] for n, v in values.items()}}
        return True


def known_goals(goal_maps):
    """Retain known active tasks even while another server has never emitted status."""
    seen = [v for v in goal_maps.values() if v is not None]
    return None if not seen else {k: state for v in seen for k, state in v.items()}

"""Offline native replay/pi05 action preparation. CLI never sends robot commands."""
import argparse
import json
from pathlib import Path
from trajectory import replay_records, policy_chunk, MODEL


def prepare(kind, source, snapshot, contract):
    if snapshot.get('model_sha256') != MODEL or snapshot.get('reference_source') != 'published native command; never encoder reseeding':
        raise ValueError('Native command snapshot identity required; measured states are not start targets')
    if not snapshot.get('ready'):
        raise ValueError('Fresh native commands/feedback required')
    from native_full22 import is_full22, prepare_full22
    if is_full22(kind, source):
        return prepare_full22(kind, source, snapshot, contract)
    factory = replay_records if kind == 'replay' else policy_chunk
    plan = factory(source, snapshot['q_command'], contract)
    if snapshot.get('active_goal_ids'):
        from trajectory import build_plan
        source = {**plan['source'], 'preparation_active_goal_ids': snapshot['active_goal_ids'],
                  'execution_requires_confirmed_idle_server': True}
        plan = build_plan(plan['points'], plan['times_s'], plan['initial_command'], contract,
                          kind=kind, source=source)
    return plan


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('kind', choices=['replay', 'pi05'])
    p.add_argument('--source', required=True, type=Path)
    p.add_argument('--snapshot', required=True, type=Path)
    p.add_argument('--contract', type=Path, default=Path(__file__).with_name('motion_contract.json'))
    p.add_argument('--output', required=True, type=Path)
    a = p.parse_args()
    source = [json.loads(line) for line in a.source.read_text().splitlines() if line.strip()] if a.kind == 'replay' else json.loads(a.source.read_text())
    plan = prepare(a.kind, source, json.loads(a.snapshot.read_text()), json.loads(a.contract.read_text()))
    a.output.write_text(json.dumps(plan, indent=2, allow_nan=False) + '\n')
    print(json.dumps({'plan': str(a.output), 'sha256': plan['sha256'], 'controller': plan['controller'],
                      'duration_s': plan['times_s'][-1], 'joint_commands_sent': 0,
                      'controller_switches': 0, 'live_accepted': False}))


if __name__ == '__main__':
    main()

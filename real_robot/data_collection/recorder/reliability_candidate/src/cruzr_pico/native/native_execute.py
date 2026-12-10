"""P6000 entry for inspection, native replay preparation and named pi05 action chunks.

Defaults to preparation only. Execution is additionally gated by the robot's
native timing/cancellation acceptance contract; it never switches controllers.
"""
import argparse
import json
import shlex
import subprocess
import uuid
from pathlib import Path
from adapter import prepare

ROOT = Path(__file__).parent
REMOTE = '/home/walker/cruzr_native_manipulation'
HOST = 'walker@192.168.11.2'


def remote(args, timeout=15, stdin=None):
    result = subprocess.run(['ssh', '-n' if stdin is None else '-T', '-o', 'BatchMode=yes',
                             '-o', 'ConnectTimeout=3', HOST, shlex.join(args)],
                            input=stdin, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout)[-1800:])
    return result.stdout


def inspect_native():
    runtime = json.loads(remote(['python3', REMOTE+'/sync_adapter_runtime.py']))['runtime']
    output = runtime+'/snapshot_'+uuid.uuid4().hex+'.json'
    program = 'source /opt/ros/humble/setup.bash; exec '+shlex.join(
        ['python3', runtime+'/observe.py', '--seconds', '2', '--output', output])
    remote(['docker', 'exec', 'walker-ros.ros2-1', 'bash', '-lc', program])
    return json.loads(remote(['cat', output]))


def make_policy_request(actions, schema, checkpoint_id, observation_id):
    """Model clients call after policy output transforms/denormalization, never on raw network tensors."""
    from trajectory import MODEL
    return {'model_sha256': MODEL, 'action_schema': schema,
            'actions': actions.tolist() if hasattr(actions, 'tolist') else actions,
            'checkpoint_id': checkpoint_id, 'observation_id': observation_id}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('kind', choices=['inspect', 'capabilities', 'replay', 'pi05'])
    p.add_argument('--source', type=Path)
    p.add_argument('--snapshot', type=Path)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--execute', action='store_true')
    a = p.parse_args()
    if a.kind in ('inspect','capabilities') and a.execute:
        p.error('Inspection is read-only')
    if a.kind not in ('inspect','capabilities') and a.source is None:
        p.error('Named replay/policy source is required')
    if a.kind == 'capabilities':
        value = json.loads((ROOT/'capabilities.json').read_text())
        a.output.write_text(json.dumps(value,indent=2)+'\n')
        print(json.dumps({'capabilities':str(a.output),'controller':value['controller'],'robot_goals_sent':0}))
        return
    snapshot = json.loads(a.snapshot.read_text()) if a.snapshot else inspect_native()
    if a.kind == 'inspect':
        a.output.write_text(json.dumps(snapshot, indent=2, allow_nan=False)+'\n')
        print(json.dumps({'snapshot': str(a.output), 'ready': snapshot['ready'],
                          'active_goal_ids': snapshot['active_goal_ids'], 'robot_goals_sent': 0}))
        return
    contract = json.loads((ROOT/'motion_contract.json').read_text())
    source = [json.loads(line) for line in a.source.read_text().splitlines() if line.strip()] if a.kind == 'replay' else json.loads(a.source.read_text())
    plan = prepare(a.kind, source, snapshot, contract)
    a.output.write_text(json.dumps(plan, indent=2, allow_nan=False)+'\n')
    if not a.execute:
        print(json.dumps({'plan': str(a.output), 'sha256': plan['sha256'], 'robot_goals_sent': 0,
                          'controller': 'manipulation_controller', 'live_accepted': False}))
        return
    if contract.get('live_action_execution_accepted') is not True:
        raise RuntimeError('Plan saved; native timing/cancel awaits acceptance. No robot goal sent.')
    path = '/tmp/cruzr_native_action_request_'+uuid.uuid4().hex+'.json'
    # JSON travels over stdin to a fixed writer, never through shell interpolation.
    writer = 'import pathlib,sys;pathlib.Path(sys.argv[1]).write_bytes(sys.stdin.buffer.read())'
    remote(['python3', '-c', writer, path], stdin=json.dumps(plan, allow_nan=False))
    result = remote(['python3', REMOTE+'/action_supervisor.py', '--plan', path, '--execute'],
                    timeout=plan['times_s'][-1]+40)
    print(result, end='')


if __name__ == '__main__':
    main()

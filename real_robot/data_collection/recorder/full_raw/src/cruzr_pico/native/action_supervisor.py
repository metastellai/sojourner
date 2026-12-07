"""One native trajectory job on the motion host. Default validates only; --execute stays acceptance-gated."""
import argparse
import fcntl
import json
import os
import selectors
import shlex
import signal
import subprocess
import time
import uuid
from pathlib import Path
import native_session
from action_state import mark, resolve
from trajectory import validate_plan
from process_control import finish_worker

ROOT = Path('/home/walker/cruzr_native_manipulation')
RUNTIME = Path('/tmp/cruzr_native_action_runtime')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--plan', required=True, type=Path)
    p.add_argument('--execute', action='store_true')
    a = p.parse_args()
    source = json.loads(a.plan.read_text())
    whole = source.get('schema') == 'cruzr_fullbody_plan_v1'
    contract_name = 'fullbody_contract.json' if whole else 'motion_contract.json'
    contract = json.loads((ROOT/contract_name).read_text())
    plan = validate_plan(source, contract)
    if not a.execute:
        print(json.dumps({'validated': True, 'plan_sha256': plan['sha256'],
                          'native_task': plan['action_task'], 'robot_goals_sent': 0,
                          'live_accepted': contract.get('live_action_execution_accepted', False)}))
        return
    if contract.get('live_action_execution_accepted') is not True:
        raise RuntimeError('Native task timing/cancel remains awaiting on-site acceptance; no goal submitted')
    if whole and contract.get('fullbody_live_execution_accepted') is not True:
        raise RuntimeError('Full-body timing/start preparation/stop remains awaiting on-site acceptance')
    RUNTIME.mkdir(exist_ok=True)
    with (ROOT/'.action_worker.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        reply = native_session.execute('start', mode=plan['kind'])
        session = reply['session']
        goal_id = uuid.uuid4().hex
        run = ROOT/'runs'/(str(time.time_ns())+'_'+session)
        run.mkdir(parents=True)
        folder = RUNTIME/session
        folder.mkdir()
        # Restore runtime from verified host sources, never instantiate factory components here.
        manifest = json.loads((ROOT/'manifest.json').read_text())['files']
        import hashlib
        for name in ('action_worker.py', 'trajectory.py', 'ros_observer.py',
                     'execution_observation.py', 'native_full22.py', 'native_gripper_codec.py',
                     'fullbody.py', contract_name):
            data = (ROOT/name).read_bytes()
            if hashlib.sha256(data).hexdigest() != manifest[name]:
                native_session.execute('stop', session)
                raise RuntimeError('Native adapter source identity changed: '+name)
            (folder/('motion_contract.json' if name == contract_name else name)).write_bytes(data)
        (folder/'plan.json').write_text(json.dumps(plan, allow_nan=False))
        intent = mark(ROOT, session, goal_id, plan['sha256'])
        args = ['python3', str(folder/'action_worker.py'), '--plan', str(folder/'plan.json'),
                '--contract', str(folder/'motion_contract.json'), '--owner', str(native_session.OWNER),
                '--monitor', str(native_session.STATUS), '--session', session, '--goal-id', goal_id]
        command = 'source /opt/ros/humble/setup.bash; exec '+shlex.join(args)
        child = None
        events = []
        interrupted = [False]
        def stop(*_):
            interrupted[0] = True
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, stop)
        try:
            with (run/'events.jsonl').open('w', buffering=1) as journal, (run/'stderr.log').open('w') as err:
                child = subprocess.Popen(['docker', 'exec', 'walker-ros.ros2-1', 'bash', '-lc', command],
                                         stdout=subprocess.PIPE, stderr=err, bufsize=0)
                selector = selectors.DefaultSelector()
                selector.register(child.stdout, selectors.EVENT_READ)
                buffered = bytearray()
                def consume(data):
                    buffered.extend(data)
                    while b'\n' in buffered:
                        line, _, remainder = buffered.partition(b'\n')
                        buffered[:] = remainder
                        text = line.decode(errors='replace')
                        journal.write(text+'\n')
                        try:
                            events.append(json.loads(text))
                        except ValueError:
                            pass
                renewed = time.monotonic()
                born = renewed
                stop_at = None
                while True:
                    for key, _ in selector.select(.1):
                        data = os.read(key.fd, 65536)
                        if data:
                            consume(data)
                        else:
                            selector.unregister(key.fileobj)
                    now = time.monotonic()
                    if interrupted[0] and stop_at is None:
                        native_session.execute('stop', session)
                        stop_at = now
                    if now-renewed > .5 and stop_at is None:
                        try:
                            native_session.execute('heartbeat', session)
                        except Exception:
                            native_session.execute('stop', session)
                            stop_at = now
                        renewed = now
                    if child.poll() is not None:
                        consume(child.stdout.read())
                        if buffered:
                            journal.write(buffered.decode(errors='replace'))
                        journal.flush()
                        os.fsync(journal.fileno())
                        break
                    if now-born > plan['times_s'][-1]+15 or (stop_at and now-stop_at > 12):
                        raise RuntimeError('Native worker failed to finish bounded cancellation')
        finally:
            # Killing an RPC client is not equivalent to cancelling the native task.
            # Unresolved native goals always retain their durable marker.
            exited = False
            cleanup = None
            try:
                if child is not None and child.poll() is None:
                    native_session.execute('stop', session)
                cleanup = finish_worker(folder/'action_worker.py', session, goal_id,
                                        child is None or child.poll() is None)
                if child is not None:
                    try:
                        child.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        child.terminate()
                        try:
                            child.wait(timeout=1)
                        except subprocess.TimeoutExpired:
                            child.kill()
                            child.wait(timeout=1)
                exited = child is not None and child.poll() is not None
            except Exception as error:
                cleanup = {'error': str(error)}
            clean = resolve(ROOT, intent, events, exited)
            if clean:
                native_session.execute('stop', session)
            print(json.dumps({'session': session, 'goal_id': goal_id, 'run': str(run),
                              'intent_resolved': clean, 'controller_switches': 0,
                              'container_cleanup': cleanup,
                              'returncode': None if child is None else child.poll()}), flush=True)
            if not clean:
                raise RuntimeError('Native task outcome unresolved; new input handover remains blocked')
        if child.returncode:
            raise RuntimeError('Native task failed; inspect '+str(run))


if __name__ == '__main__':
    main()

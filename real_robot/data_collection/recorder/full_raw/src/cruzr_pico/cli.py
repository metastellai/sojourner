"""One CLI for collection, offline checks and native replay preparation."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from .dataset import check_episode

ROOT = Path(__file__).resolve().parents[2]
MODULES = Path(__file__).parent
DEFAULT_DATA = Path('/home/ubuntu/zihan/data/cruzr_pico/episodes')

def run_module(folder, script, arguments):
    return subprocess.call([sys.executable, str(MODULES/folder/script), *map(str, arguments)])

def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    web = sub.add_parser('web'); web.add_argument('--root', type=Path, default=DEFAULT_DATA)
    web.add_argument('--host', default='0.0.0.0'); web.add_argument('--port', type=int, default=8878)
    whole = sub.add_parser('fullbody'); whole.add_argument('episode',type=Path)
    whole.add_argument('--output',type=Path,required=True); whole.add_argument('--speed',type=float,choices=[.5,1.],default=.5)
    whole.add_argument('--from-s',type=float,default=0.); whole.add_argument('--to-s',type=float)
    status = sub.add_parser('status'); status.add_argument('--root', type=Path, default=DEFAULT_DATA)
    record = sub.add_parser('record'); record.add_argument('recorder_args', nargs=argparse.REMAINDER)
    data = sub.add_parser('dataset'); ds = data.add_subparsers(dest='operation', required=True)
    check = ds.add_parser('check'); check.add_argument('episode', type=Path); check.add_argument('--output', type=Path)
    lerobot = ds.add_parser('lerobot'); lerobot.add_argument('episode', type=Path); lerobot.add_argument('--output', type=Path)
    lerobot.add_argument('--dataset-python', default=None)
    export = ds.add_parser('export'); export.add_argument('episode', type=Path)
    export.add_argument('--from-s', type=float, default=0.); export.add_argument('--to-s', type=float)
    export.add_argument('--output', type=Path)
    replay = sub.add_parser('replay'); rs = replay.add_subparsers(dest='operation', required=True)
    rs.add_parser('capabilities')
    inspect = rs.add_parser('inspect'); inspect.add_argument('--output', type=Path, required=True)
    prepare = rs.add_parser('prepare'); prepare.add_argument('--source', type=Path, required=True)
    prepare.add_argument('--snapshot', type=Path, required=True); prepare.add_argument('--output', type=Path, required=True)
    rs.add_parser('execute')
    a = p.parse_args()
    if a.command == 'web':
        from .web import serve
        serve(a.root,a.host,a.port); return 0
    if a.command == 'fullbody':
        if json.loads((a.episode/'session.json').read_text()).get('capture_training_contract',{}).get('schema') in ('cruzr_capture_training_v3_native_base','cruzr_capture_training_v4_published_action','cruzr_capture_training_v5_matched_vectors'):
            p.error('Mobile full-body replay is not accepted; the legacy upper-body planner cannot omit wheel commands')
        sys.path.insert(0,str(MODULES/'native'))
        from fullbody import export_episode, prepare
        if a.output.exists(): p.error('Output directory already exists')
        a.output.mkdir(parents=True)
        source = export_episode(a.episode,from_s=a.from_s,to_s=a.to_s)
        (a.output/'source.json').write_text(json.dumps(source,ensure_ascii=False,allow_nan=False))
        plan = prepare(source,json.loads((MODULES/'native/fullbody_contract.json').read_text()),speed=a.speed)
        (a.output/'plan.json').write_text(json.dumps(plan,ensure_ascii=False,allow_nan=False))
        print(json.dumps({k:v for k,v in plan.items() if k != 'tracks'},ensure_ascii=False,indent=2));return 0
    if a.command == 'status':
        path = a.root/'status.json'
        value = json.loads(path.read_text()) if path.exists() else {'phase': 'not_started', 'root': str(a.root)}
        if path.exists():
            import time
            value['status_age_s'] = (time.time_ns()-value.get('updated_wall_ns', 0))/1e9
            value['status_fresh'] = value['status_age_s'] < 6
        print(json.dumps(value, ensure_ascii=False, indent=2)); return 0
    if a.command == 'record':
        return run_module('recording', 'teleop_blackbox.py', a.recorder_args[1:] if a.recorder_args[:1] == ['--'] else a.recorder_args)
    if a.command == 'dataset':
        if a.operation == 'lerobot':
            if a.dataset_python is None:
                from .dataset_runtime import dataset_python
                a.dataset_python=dataset_python()
            argv = [a.dataset_python, '-m', 'cruzr_pico.lerobot_export', str(a.episode)]
            if a.output is not None: argv += ['--output', str(a.output)]
            return subprocess.call(argv, env={**os.environ, 'PYTHONPATH':str(MODULES.parent),
                'HF_HUB_OFFLINE':'1', 'HF_DATASETS_OFFLINE':'1', 'OMP_NUM_THREADS':'1',
                'OPENBLAS_NUM_THREADS':'1', 'MKL_NUM_THREADS':'1'})
        if a.operation == 'check':
            result = check_episode(a.episode)
            if a.output:
                a.output.parent.mkdir(parents=True, exist_ok=True)
                with a.output.open('x') as f: json.dump(result, f, ensure_ascii=False, indent=2)
            print(json.dumps(result, ensure_ascii=False, indent=2)); return 2 if result['blockers'] else 0
        output = a.output or a.episode/'derived'/'arm_commands.jsonl'
        if output.exists() or output.with_suffix('.receipt.json').exists():
            p.error('Export already exists; choose a new output path')
        output.parent.mkdir(parents=True, exist_ok=True)
        argv = ['--session', a.episode, '--from-s', a.from_s, '--output', output]
        if a.to_s is not None: argv += ['--to-s', a.to_s]
        return run_module('native', 'export_records.py', argv)
    if a.operation == 'capabilities':
        print((MODULES/'native/capabilities.json').read_text()); return 0
    if a.operation == 'execute':
        p.exit(2, 'Live replay is not accepted. No robot request sent. Timing, start-pose preparation and cancellation require acceptance.\n')
    if a.output.exists(): p.error('Plan already exists; choose a new output path')
    a.output.parent.mkdir(parents=True, exist_ok=True)
    if a.operation == 'inspect':
        return run_module('native', 'native_execute.py', ['inspect', '--output', a.output])
    return run_module('native', 'adapter.py', ['replay', '--source', a.source,
                       '--snapshot', a.snapshot, '--output', a.output])

if __name__ == '__main__': raise SystemExit(main())

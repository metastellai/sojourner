"""Build a fixed Git revision without switching or restarting live services."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tarfile
import argparse
import os

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--working-tree-snapshot',action='store_true')
    args=parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    def git(*args): return subprocess.check_output(['git','-C',str(root),*args])
    dirty=bool(git('status','--porcelain').strip())
    if args.working_tree_snapshot:
        paths=[p for name in ['src','scripts','docs','tests','pyproject.toml','README.md','dataset-requirements.lock']
               for p in ([root/name] if (root/name).is_file() else (root/name).rglob('*'))
               if p.is_file() and '__pycache__' not in p.parts and p.suffix not in ('.pyc','.base-before')]
        if any(p.is_symlink() for p in paths):raise RuntimeError('Working snapshot cannot include symlinks')
        files={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
        digest=hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest()
        release=root.parent/'cruzr_pico_runtime'/'releases'/('capture_'+digest[:20])
        if not release.exists():
            release.mkdir(parents=True)
            for p in paths:
                dest=release/p.relative_to(root);dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(p.read_bytes());dest.chmod(0o555 if os.access(p,os.X_OK) else 0o444)
            (release/'release.json').write_text(json.dumps({'git_commit':git('rev-parse','HEAD').decode().strip(),
                'working_tree_dirty':dirty,'source_snapshot_sha256':digest,'files':files,
                'live_B_binding_accepted':False,'live_replay_accepted':False},indent=2)+'\n')
        print(json.dumps({'release':str(release),'source_snapshot_sha256':digest,'working_tree_dirty':dirty,'activated':False}));return
    if dirty: raise SystemExit('Commit or remove untracked changes before building a release')
    commit = git('rev-parse','HEAD').decode().strip()
    release = root.parent/'cruzr_pico_runtime'/'releases'/commit
    if release.exists(): raise SystemExit('Release already exists: '+str(release))
    archive = git('archive','--format=tar','HEAD')
    release.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for member in tar.getmembers():
            if member.issym() or member.islnk() or not (member.isfile() or member.isdir()):
                raise RuntimeError('Unsupported release member: '+member.name)
            target=(release/member.name).resolve()
            if not target.is_relative_to(release.resolve()): raise RuntimeError('Unsafe archive path')
        tar.extractall(release)
    files = {str(p.relative_to(release)):hashlib.sha256(p.read_bytes()).hexdigest()
             for p in release.rglob('*') if p.is_file()}
    (release/'release.json').write_text(json.dumps({'git_commit':commit,'working_tree_dirty':False,
        'files':files,'live_B_binding_accepted':False,'live_replay_accepted':False},indent=2)+'\n')
    print(json.dumps({'release':str(release),'git_commit':commit,'activated':False}))

if __name__ == '__main__': main()

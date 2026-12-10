"""Restore verified, prebuilt read-only reader binaries after /tmp is cleared."""
import json
from pathlib import Path
import shlex
import subprocess


DEFAULT_RUNTIME='/tmp/cruzr_capture_cpp/build/cruzr_native_cdr_reader'
MOTION_RUNTIME='/tmp/cruzr_capture_cpp/project-swap/cruzr_native_cdr_reader'


def runtime_binary(entry):
    path=entry.get('runtime_binary', DEFAULT_RUNTIME)
    if path not in (DEFAULT_RUNTIME,MOTION_RUNTIME):
        raise ValueError('Invalid native reader runtime path')
    return path


def restore_code(entry, *, target=None):
    if target is None:
        target=runtime_binary(entry)
    source=entry['persistent_binary'];digest=entry['binary_sha256']
    if not source.startswith('/home/walker/cruzr_capture_reader/') or len(digest)!=64:
        raise ValueError('Invalid native reader deployment entry')
    # Run on the host, before entering the ROS container. Atomic replacement
    # preserves executing readers; mkstemp avoids races between two relays.
    return "\n".join([
        'from pathlib import Path', 'import hashlib,os,tempfile',
        's=Path('+repr(source)+');p=Path('+repr(target)+')',
        'expected='+repr(digest),
        "assert hashlib.sha256(s.read_bytes()).hexdigest()==expected,'Persistent reader fingerprint mismatch'",
        'p.parent.mkdir(parents=True,exist_ok=True)',
        'if not p.exists() or hashlib.sha256(p.read_bytes()).hexdigest()!=expected:',
        " fd,name=tempfile.mkstemp(prefix=p.name+'.restore-',dir=str(p.parent))",
        ' try:',
        "  with os.fdopen(fd,'wb') as stream:stream.write(s.read_bytes())",
        '  os.chmod(name,0o755);os.replace(name,p)',
        ' finally:',
        '  if os.path.exists(name):os.unlink(name)',
        "assert hashlib.sha256(p.read_bytes()).hexdigest()==expected,'Restored reader fingerprint mismatch'",
    ])


def launch_code(entry, inner):
    return restore_code(entry)+"\nos.execvp('docker',['docker','exec','-i','walker-ros.ros2-1','bash','-lc',"+repr(inner)+"])\n"


def validate_manifest_sources(manifest):
    import hashlib
    for entry in manifest['hosts'].values():
        source=entry.get('source_file','native_raw_reader.cpp')
        if source not in ('native_raw_reader.cpp','native_raw_reader_vision.cpp'):
            raise ValueError('Invalid native reader source file')
        expected=hashlib.sha256(Path(__file__).with_name(source).read_bytes()).hexdigest()
        if entry.get('source_sha256')!=expected:
            raise RuntimeError('Pinned reader binary/source version mismatch')


def prepare_readers():
    path=Path(__file__).with_name('native_reader_manifest.json')
    if not path.exists():raise RuntimeError('Pinned native reader manifest missing')
    manifest=json.loads(path.read_text())
    validate_manifest_sources(manifest)
    for host,entry in manifest['hosts'].items():
        code=restore_code(entry)+"\nprint(expected)"
        reply=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=4',host,
            'python3 -c '+shlex.quote(code)],capture_output=True,text=True,timeout=12)
        if reply.returncode or reply.stdout.split()!=[entry['binary_sha256']]:
            raise RuntimeError('Native reader restore/identity failed: '+host)
    return manifest

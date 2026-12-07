"""Install a verified flat project release atomically per file, preserving executable permissions."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tarfile


def install_bundle(root, archive, backup):
    root, backup = Path(root), Path(backup)
    with tarfile.open(archive) as stream:
        entries = stream.getmembers()
        if (len({e.name for e in entries}) != len(entries)
                or any(not e.isfile() or Path(e.name).name != e.name for e in entries)):
            raise ValueError('Release must contain unique flat regular files')
        bundle = {e.name: stream.extractfile(e).read() for e in entries}
        archive_modes = {e.name:e.mode & 0o777 for e in entries}
    manifest = json.loads(bundle['manifest.json'])
    expected = manifest['files']
    if set(bundle)-set(expected)-{'manifest.json'}:
        raise ValueError('Unmanifested release member')
    modes = manifest.get('file_modes', {})
    if manifest.get('controller') == 'manipulation_controller' and modes.get('start_input_backend.bash') != '0755':
        raise ValueError('Native input launcher executable mode must be explicitly pinned')
    for name, digest in expected.items():
        if Path(name).name != name:
            raise ValueError('Invalid manifest path')
        data = bundle[name] if name in bundle else (root/name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError('Release hash mismatch before installation: '+name)
    for name, mode in modes.items():
        if name not in expected or len(mode) != 4 or any(c not in '01234567' for c in mode):
            raise ValueError('Invalid release file mode')
    backup.mkdir(parents=True, exist_ok=False)
    original = {}
    for name in bundle:
        path = root/name
        original[name] = path.stat().st_mode & 0o777 if path.exists() else None
        if path.exists():
            shutil.copy2(path, backup/name)
    (backup/'file_modes_before.json').write_text(json.dumps(original, indent=2)+'\n')
    try:
        # Publish the manifest last. New sources are not declared complete mid-copy.
        for name in [n for n in bundle if n != 'manifest.json']+['manifest.json']:
            path = root/name
            pending = path.with_name(path.name+'.pending')
            with pending.open('wb') as output:
                output.write(bundle[name]); output.flush(); os.fsync(output.fileno())
            mode = int(modes[name],8) if name in modes else original[name]
            pending.chmod(archive_modes[name] if mode is None else mode)
            pending.replace(path)
        for name, digest in expected.items():
            if hashlib.sha256((root/name).read_bytes()).hexdigest() != digest:
                raise RuntimeError('Installed release hash mismatch: '+name)
        for name, mode in modes.items():
            if (root/name).stat().st_mode & 0o777 != int(mode,8):
                raise RuntimeError('Installed release mode mismatch: '+name)
    except BaseException:
        for name, mode in original.items():
            path = root/name
            if mode is None:
                path.unlink(missing_ok=True)
            else:
                shutil.copy2(backup/name, path)
        raise
    return {'root':str(root), 'backup':str(backup), 'files_verified':len(expected),
            'manifest_sha256':hashlib.sha256((root/'manifest.json').read_bytes()).hexdigest(),
            'file_modes':{n:format((root/n).stat().st_mode & 0o777,'04o') for n in modes}}

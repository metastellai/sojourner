"""Pinned independent CPU dataset runtime, separate from ROS and IsaacLab."""
import importlib.metadata
import json
from pathlib import Path
import sys

SPEC=Path(__file__).with_name('dataset_runtime.json')


def dataset_python():
    spec=json.loads(SPEC.read_text())
    return spec['python']


def verify_runtime():
    spec=json.loads(SPEC.read_text());prefix=Path(spec['prefix']).resolve()
    if Path(sys.prefix).resolve()!=prefix:raise RuntimeError('Use the pinned independent dataset interpreter: '+spec['python'])
    if sys.version.split()[0]!=spec['python_version']:raise RuntimeError('Dataset Python version changed')
    for name,version in spec['packages'].items():
        if importlib.metadata.version(name)!=version:raise RuntimeError('Dataset dependency changed: '+name)
    for entry in sys.path:
        if 'site-packages' in entry and not Path(entry).resolve().is_relative_to(prefix):
            raise RuntimeError('External site-packages leaked into dataset environment: '+entry)
    return {'prefix':str(prefix),'isolated':True,'lock_sha256':spec['lock_sha256']}

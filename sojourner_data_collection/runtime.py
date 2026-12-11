"""Native paths for the shared Docker and uv adapter."""

import importlib.util
from pathlib import Path

from .context import asset


def common(root, cfg):
    spec = importlib.util.spec_from_file_location(
        "sojourner_common_data_collection", asset("launcher.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ROOT = Path(cfg["bundle_root"])
    module.CONFIG = root / "config"
    module.DATA = Path(cfg["data_root"])
    module.STATE = module.DATA / "portable-status.json"
    return module

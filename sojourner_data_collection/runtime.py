"""Host adapter reusing the packaged Docker adapter, never a second recorder engine."""

import importlib.util
import os
import shlex
import sys
from pathlib import Path

from .context import asset


def common(root, cfg):
    spec = importlib.util.spec_from_file_location(
        "sojourner_common_data_collection", asset("launcher.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ROOT = Path(cfg["bundle_root"])
    module.REC = module.ROOT / "profiles/recorder"
    module.WEB = module.ROOT / "profiles/web"
    module.NATIVE = module.ROOT / "native_p6000"
    module.CONFIG = root / "config"
    module.DATA = Path(cfg["data_root"])
    module.STATE = module.DATA / "portable-status.json"
    module.WEB_HOST = cfg.get("web_host", "0.0.0.0")
    module.WEB_PORT = int(cfg.get("web_port", 8878))
    return module


def input_context(module, cfg):
    sys.path[:0] = [str(module.REC / "src"), str(module.REC / "src/cruzr_pico/recording")]
    import input_channel

    # The original RawInputChannel stores this function object as its default reader.
    # Change only its root default; PID/boot/code/B-mask/SCM_CREDENTIALS checks remain intact.
    input_channel.guard_status.__defaults__ = (Path(cfg["native_input_root"]),)


def ssh_wrapper(root, cfg):
    folder = root / "run/bin"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = Path(cfg["ssh_dir"]) / "id_ed25519"
    known = Path(cfg["ssh_dir"]) / "known_hosts"
    args = [
        "/usr/bin/ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "UserKnownHostsFile=" + str(known),
        "-o",
        "IdentitiesOnly=yes",
        "-i",
        str(key),
    ]
    path = folder / "ssh"
    path.write_text("#!/bin/sh\nexec " + shlex.join(args) + ' "$@"\n')
    path.chmod(0o700)
    os.environ["PATH"] = str(folder) + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin")

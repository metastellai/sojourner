"""External configuration and deterministic ROS environment; never creates ROS clients."""

import importlib.resources
import json
import os
from pathlib import Path

SCHEMA = "sojourner_data_collection_host_v1"
LEGACY_SCHEMA = "sojourner_uv_data_collection_v1"


def asset(name):
    source = Path(__file__).resolve().parents[1] / "deploy/docker_data_collection" / name
    if source.is_file():
        return source
    return Path(str(importlib.resources.files("sojourner_data_collection") / "_assets" / name))


def atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(path)


def load(root):
    path = root / "config/host.json"
    value = json.loads(path.read_text())
    if value.get("schema") not in {SCHEMA, LEGACY_SCHEMA}:
        raise ValueError("Not an initialized uv data collection config")
    for name in ["bundle_root", "data_root", "native_input_root", "ros_prefix", "ssh_dir"]:
        if not Path(value[name]).is_absolute():
            raise ValueError(name + " must be an absolute host path")
    return value


def initialize(root):
    root.mkdir(parents=True, exist_ok=True)
    for name in ["config", "run", "logs", "ssh", "data/episodes"]:
        (root / name).mkdir(parents=True, exist_ok=True, mode=0o700)
    path = root / "config/host.json"
    if not path.exists():
        atomic(
            path,
            {
                "schema": SCHEMA,
                "installed_sdk": "0.3.0",
                "target_sdk": "0.4.1",
                "bundle_root": "/srv/vendor/capture-fixed-source",
                "data_root": str(root / "data"),
                "native_input_root": "/srv/cruzr-host/native-input",
                "ros_prefix": "/opt/ros/humble",
                "interface_roots": [
                    "/srv/vendor/ros-interfaces/install",
                    "/srv/vendor/imu-interfaces/install",
                ],
                "ssh_dir": str(root / "ssh"),
                "web_host": "127.0.0.1",
                "web_external_access_approved": False,
                "web_port": 8878,
            },
        )
    dds = root / "config/dds.xml"
    if not dds.exists():
        dds.write_bytes(asset("config.example/dds.xml").read_bytes())
    return {"initialized": True, "root": str(root), "config": str(path), "started": False}


def environment(root, cfg, *, fixture=False):
    env = os.environ.copy()
    prefixes = [Path(cfg["ros_prefix"])]
    for base in cfg.get("interface_roots", []):
        base = Path(base)
        if (base / "share/ament_index").is_dir():
            prefixes.append(base)
        if base.is_dir():
            prefixes.extend(p for p in sorted(base.iterdir()) if (p / "share/ament_index").is_dir())
    py = []
    for p in prefixes:
        for rel in [
            "local/lib/python3.10/dist-packages",
            "lib/python3.10/site-packages",
            "lib/python3.10/dist-packages",
        ]:
            if (p / rel).is_dir():
                py.append(str(p / rel))
    libraries = []
    for prefix in prefixes:
        libraries.extend(
            str(p) for p in [prefix / "lib", prefix / "lib/x86_64-linux-gnu"] if p.is_dir()
        )
        libraries.extend(str(p) for p in sorted(prefix.glob("opt/*/lib")) if p.is_dir())
    env.update(
        {
            "PYTHONPATH": os.pathsep.join(py),
            "LD_LIBRARY_PATH": os.pathsep.join(libraries),
            "AMENT_PREFIX_PATH": os.pathsep.join(map(str, prefixes)),
            "ROS_DISTRO": "humble",
            "ROS_PYTHON_VERSION": "3",
            "ROS_DOMAIN_ID": "193" if fixture else "0",
            "ROS_LOCALHOST_ONLY": "1" if fixture else "0",
            "RMW_IMPLEMENTATION": "rmw_fastrtps_cpp",
            "FASTRTPS_DEFAULT_PROFILES_FILE": str(asset("fixture_dds.xml"))
            if fixture
            else str(root / "config/dds.xml"),
            "ROS_HOME": str(root / "run/ros"),
            "ROS_LOG_DIR": str(root / "logs/ros"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUNBUFFERED": "1",
        }
    )
    env.pop("CRUZR_DATA_COLLECTION_FIXTURE", None)
    if fixture:
        env["CRUZR_DATA_COLLECTION_FIXTURE"] = "1"
    return env

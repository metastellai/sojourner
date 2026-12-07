#!/usr/bin/env python3
"""Explicit offline build. Run on an authorized Linux/amd64 Docker builder, never deploy."""

import argparse
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = "sha256:f187e7d2da8207a0a373842584359a38728ada44c8944d2e38641d0129e5d78e"


def call(args):
    subprocess.run(args, check=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--interfaces", type=Path, required=True)
    p.add_argument("--imu-interfaces", type=Path, required=True)
    p.add_argument("--base", default=BASE)
    p.add_argument("--tag", default="cruzr-data-collection-host:20261202-local")
    a = p.parse_args()
    if a.work.exists() and any(a.work.iterdir()):
        raise SystemExit(
            "Choose a new empty build directory; existing releases are never overwritten"
        )
    profiles = a.repo / "real_robot/data_collection/pico/profiles"
    if not profiles.is_dir():
        # Previously verified external snapshots keep their original path and byte identity.
        profiles = a.repo / "real_robot/capture/pico/profiles"
    for root in (
        profiles / "recorder",
        profiles / "web",
        a.repo / "real_robot/control/manipulation/profiles/p6000",
    ):
        spec = json.loads((root / "SOURCE_ORIGIN.json").read_text())
        for name, item in spec["files"].items():
            if hashlib.sha256((root / name).read_bytes()).hexdigest() != item["sha256"]:
                raise SystemExit("source differs: " + str(root / name))
    arch = subprocess.check_output(
        ["docker", "image", "inspect", a.base, "--format", "{{.Os}}/{{.Architecture}}"], text=True
    ).strip()
    if arch != "linux/amd64":
        raise SystemExit("A local pinned Linux/amd64 source image is required")
    ctx = a.work / "context"
    ctx.mkdir(parents=True)
    (a.work / "evidence").mkdir()
    for profile in ["recorder", "web"]:
        shutil.copytree(
            profiles / profile,
            ctx / "profiles" / profile,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    shutil.copytree(
        a.repo / "real_robot/control/manipulation/profiles/p6000",
        ctx / "native_p6000",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    (ctx / "model").mkdir()
    shutil.copy2(
        a.repo / "cruzr_s2_description/urdf/cruzr_s2_v1/cruzr_s2_v1.urdf",
        ctx / "model/cruzr_s2_v1.urdf",
    )
    for name in ["Dockerfile", "launcher.py", "entrypoint.sh", "fixture_dds.xml"]:
        shutil.copy2(HERE / name, ctx / name)
    call(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--ipc",
            "private",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--tmpfs",
            "/tmp:rw,size=64m",
            "--pids-limit",
            "256",
            "--memory",
            "3g",
            "--cpus",
            "2",
            "--user",
            "1000:1000",
            "-v",
            str(ctx.resolve()) + ":/output",
            "-v",
            str(HERE / "extract_runtime.py") + ":/extract.py:ro",
            "--entrypoint",
            "/usr/bin/python3",
            a.base,
            "-B",
            "/extract.py",
        ]
    )
    for source, dest in [(a.interfaces, "interfaces"), (a.imu_interfaces, "imu_interfaces")]:
        shutil.copytree(
            source,
            ctx / "runtime/opt" / dest,
            symlinks=False,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    manifest = {
        str(f.relative_to(ctx / "runtime")): hashlib.sha256(f.read_bytes()).hexdigest()
        for f in (ctx / "runtime").rglob("*")
        if f.is_file()
    }
    (ctx / "runtime_manifest.json").write_text(
        json.dumps(manifest, sort_keys=True, indent=2) + "\n"
    )
    (a.work / "evidence/BUILD_INPUTS.json").write_text(
        json.dumps(
            {
                "source_base_image": a.base,
                "architecture": arch,
                "runtime_manifest_sha256": hashlib.sha256(
                    (ctx / "runtime_manifest.json").read_bytes()
                ).hexdigest(),
                "interfaces_source": str(a.interfaces),
                "imu_interfaces_source": str(a.imu_interfaces),
                "deployment_performed": False,
            },
            indent=2,
        )
        + "\n"
    )
    call(
        [
            "docker",
            "build",
            "--network",
            "none",
            "--pull=false",
            "--provenance=false",
            "-t",
            a.tag,
            str(ctx),
        ]
    )
    print(
        subprocess.check_output(
            ["docker", "image", "inspect", a.tag, "--format", "{{.Id}}"], text=True
        ).strip()
    )


if __name__ == "__main__":
    main()

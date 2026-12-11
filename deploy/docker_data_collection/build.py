#!/usr/bin/env python3
"""Explicit offline build. Run on an authorized Linux/amd64 Docker builder, never deploy."""

import argparse
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

from launcher import bundle_folder, load_approval, verify_bundle

HERE = Path(__file__).resolve().parent


def call(args):
    subprocess.run(args, check=True)


def main():
    p = argparse.ArgumentParser()
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--bundle", type=Path, help="Preassembled local input bundle on the builder"
    )
    source.add_argument("--repo", type=Path, help="Historical local CRUZR checkout layout")
    p.add_argument("--approval", type=Path, help="Administrator-protected approval record")
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--interfaces", type=Path, required=True)
    p.add_argument("--imu-interfaces", type=Path, required=True)
    p.add_argument("--base", help="Optional assertion of the approved image ID")
    p.add_argument("--tag", default="cruzr-data-collection-host:local-review")
    a = p.parse_args()
    if a.work.exists() and any(a.work.iterdir()):
        raise SystemExit(
            "Choose a new empty build directory; existing releases are never overwritten"
        )
    approval = load_approval(a.approval)
    base = approval["base_image_id"]
    if a.base is not None and a.base != base:
        raise SystemExit("Base image must match the administrator-approved ID")
    if a.bundle:
        repo = a.bundle.resolve()
        folders = {role: bundle_folder(repo, role) for role in approval["profiles"]}
        model = repo / "model/cruzr_s2_v1.urdf"
    else:
        repo = a.repo.resolve()
        layouts = [
            repo / "real_robot/data_collection/pico/profiles",
            repo / "real_robot/capture/pico/profiles",
        ]
        present = [layout for layout in layouts if layout.is_dir()]
        if len(present) != 1:
            raise SystemExit("Supply exactly one current or historical external profile layout")
        folders = {role: present[0] / role for role in ("recorder", "web")}
        folders["host_native"] = repo / "real_robot/control/manipulation/profiles/p6000"
        model = repo / "cruzr_s2_description/urdf/cruzr_s2_v1/cruzr_s2_v1.urdf"
    verify_bundle(repo, approval, folders, model)
    inspected = (
        subprocess.check_output(
            ["docker", "image", "inspect", base, "--format", "{{.Id}} {{.Os}}/{{.Architecture}}"],
            text=True,
        )
        .strip()
        .split()
    )
    if inspected != [base, "linux/amd64"]:
        raise SystemExit("A local pinned Linux/amd64 source image is required")
    ctx = a.work / "context"
    ctx.mkdir(parents=True)
    (a.work / "evidence").mkdir()
    for profile in ("recorder", "web"):
        shutil.copytree(folders[profile], ctx / "profiles" / profile, symlinks=True)
    shutil.copytree(folders["host_native"], ctx / "host_native", symlinks=True)
    (ctx / "model").mkdir()
    shutil.copy2(model, ctx / "model/cruzr_s2_v1.urdf")
    verify_bundle(ctx.resolve(), approval)
    (ctx / "approved-release.json").write_text(json.dumps(approval, sort_keys=True) + "\n")
    (ctx / "approved-release.json").chmod(0o644)
    for name in (
        "Dockerfile",
        "launcher.py",
        "entrypoint.sh",
        "fixture_dds.xml",
    ):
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
            base,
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
                "source_base_image": base,
                "architecture": inspected[1],
                "approved_release": approval["release_id"],
                "approval_sha256": hashlib.sha256(
                    (ctx / "approved-release.json").read_bytes()
                ).hexdigest(),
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

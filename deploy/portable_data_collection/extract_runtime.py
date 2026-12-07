"""Run in pinned source image, network none. Copy only ROS/Python runtime and ELF closure."""

import concurrent.futures
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

OUT = Path("/output/runtime")
OUT.mkdir(parents=True, exist_ok=True)


def copy(src):
    p = Path(src)
    if not p.exists():
        return
    dst = OUT / str(p).lstrip("/")
    if dst.exists():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    if p.is_dir():
        shutil.copytree(
            p, dst, symlinks=False, ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
        )
    else:
        shutil.copy2(p, dst, follow_symlinks=True)


for p in [
    "/opt/ros/humble",
    "/bin/sh",
    "/usr/share/zoneinfo/Asia/Shanghai",
    "/usr/share/zoneinfo/UTC",
    "/usr/lib/python3.10",
    "/usr/lib/python3/dist-packages",
    "/etc/ssl/certs",
    "/usr/bin/python3",
    "/usr/bin/python3.10",
    "/bin/bash",
    "/usr/bin/env",
    "/usr/bin/ssh",
    "/usr/bin/nice",
    "/usr/bin/timeout",
    "/usr/bin/sha256sum",
    "/usr/bin/tar",
    "/usr/bin/dirname",
    "/usr/bin/readlink",
    "/usr/bin/uname",
    "/usr/bin/sed",
    "/usr/bin/grep",
]:
    copy(p)
files = []
for p in OUT.rglob("*"):
    if p.is_file():
        with p.open("rb") as f:
            if f.read(4) == b"\x7fELF":
                files.append("/" + str(p.relative_to(OUT)))


def libs(p):
    r = subprocess.run(["ldd", p], capture_output=True, text=True)
    return [w for w in r.stdout.split() if w.startswith("/") and Path(w).is_file()]


with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
    for paths in ex.map(libs, files):
        for p in paths:
            copy(p)
for name in ["libnss_files.so.2", "libnss_dns.so.2", "libzstd.so.1"]:
    for p in Path("/lib/x86_64-linux-gnu").glob(name):
        copy(str(p))
for p in [
    "tmp",
    "data",
    "config",
    "run",
    "host-native",
    "home/collector/.ssh",
    "opt/data-collection",
    "etc/ssh",
    "home/ubuntu/miaoyi",
    "home/ubuntu/zihan/data/cruzr_pico",
]:
    (OUT / p).mkdir(parents=True, exist_ok=True)
(OUT / "tmp").chmod(0o1777)
(OUT / "etc/passwd").write_text(
    "root:x:0:0:root:/root:/bin/bash\ncollector:x:1000:1000:collector:/home/collector:/bin/bash\n"
)
(OUT / "etc/group").write_text("root:x:0:\ncollector:x:1000:\n")
(OUT / "etc/nsswitch.conf").write_text("passwd: files\ngroup: files\nhosts: files dns\n")
(OUT / "etc/os-release").write_text(Path("/etc/os-release").read_text())
(OUT / "etc/ssh/ssh_config").write_text(
    "Host *\n  BatchMode yes\n  StrictHostKeyChecking yes\n"
    "  UserKnownHostsFile /run/ssh/known_hosts\n"
    "  IdentityFile /run/ssh/id_ed25519\n  IdentitiesOnly yes\n"
    "  ConnectTimeout 4\n  ServerAliveInterval 3\n  ServerAliveCountMax 2\n"
)
os.symlink("/host-native", OUT / "home/ubuntu/miaoyi/cruzr_native_manipulation")
os.symlink("/data/episodes", OUT / "home/ubuntu/zihan/data/cruzr_pico/episodes")
manifest = {
    str(p.relative_to(OUT)): hashlib.sha256(p.read_bytes()).hexdigest()
    for p in sorted(OUT.rglob("*"))
    if p.is_file()
}
Path("/output/runtime_manifest.json").write_text(
    json.dumps(manifest, sort_keys=True, indent=2) + "\n"
)
print(
    json.dumps(
        {
            "copied_runtime_files": len(manifest),
            "bytes": sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file()),
            "source": "pinned tare-sim image runtime only; no simulation project or home copied",
        }
    )
)

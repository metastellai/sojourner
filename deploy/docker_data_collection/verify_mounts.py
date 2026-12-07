"""Verify published bind mounts with synthetic SQLite; never run the live entrypoint."""

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXPECTED = {"/data": False, "/config": True, "/host-native": True, "/run/ssh": True}
FIXTURE = r"""
import errno,json,os,sqlite3
from pathlib import Path
os.umask(0o027)
p=Path('/data/episodes/mount-fixture');p.mkdir(parents=True,exist_ok=True)
c=sqlite3.connect(p/'fixture.db3')
c.execute('CREATE TABLE IF NOT EXISTS fixture (value TEXT)')
c.execute('INSERT INTO fixture VALUES (?)',('SIMULATION_ONLY',));c.commit();c.close()
for target in ['/config','/host-native','/run/ssh']:
 try:Path(target,'must_not_write').write_text('should not succeed')
 except OSError as e:assert e.errno in (errno.EROFS,errno.EACCES)
 else:raise AssertionError('required read-only bind is writable: '+target)
(p/'session.json').write_text(json.dumps({'simulation_only':True,'finished':True})+'\n')
"""


def run(args, *, env, cwd):
    return subprocess.run(
        args, env=env, cwd=cwd, check=True, capture_output=True, text=True, timeout=90
    ).stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--image", required=True, help="Already approved local Linux image; no pull"
    )
    parser.add_argument(
        "--work", type=Path, required=True, help="New empty isolated test directory"
    )
    args = parser.parse_args()
    if os.getuid() == 0:
        raise SystemExit("Run as the non-root host data owner to verify direct host access")
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    if any(work.iterdir()):
        raise SystemExit("Choose a new empty test directory")
    compose = HERE / "compose.yaml"
    example = HERE / ".env.example"
    env_text = (
        example.read_text()
        .replace("/srv/cruzr-data-collection", str(work / "target-host"))
        .replace("/srv/cruzr-host", str(work / "native-host"))
    )
    env_text = env_text.replace("DATA_COLLECTION_UID=1000", f"DATA_COLLECTION_UID={os.getuid()}")
    env_text = env_text.replace("DATA_COLLECTION_GID=1000", f"DATA_COLLECTION_GID={os.getgid()}")
    env_file = work / ".env"
    env_file.write_text(env_text)
    env = os.environ.copy()
    env["DATA_COLLECTION_IMAGE"] = args.image
    resolved = json.loads(
        run(
            [
                "docker",
                "compose",
                "--env-file",
                str(env_file),
                "-f",
                str(compose),
                "config",
                "--format",
                "json",
            ],
            env=env,
            cwd=work,
        )
    )
    volumes = resolved["services"]["data-collection"]["volumes"]
    assert {v["target"]: v.get("read_only", False) for v in volumes} == EXPECTED
    data = None
    for volume in volumes:
        assert volume["type"] == "bind"
        source = Path(volume["source"])
        assert work in source.parents, "fixture must never mount a production directory"
        source.mkdir(parents=True, mode=0o700)
        if volume["target"] == "/data":
            data = source
    override = work / "isolation-only.json"
    override.write_text(
        json.dumps(
            {
                "services": {
                    "data-collection": {
                        "network_mode": "none",
                        "pid": "",
                        "userns_mode": "",
                        "restart": "no",
                        "entrypoint": ["/usr/bin/python3"],
                        "command": ["-B", "-c", FIXTURE],
                        "healthcheck": {"disable": True},
                    }
                }
            }
        )
    )
    cmd = [
        "docker",
        "compose",
        "-p",
        "sojourner-mount-" + hashlib.sha256(str(work).encode()).hexdigest()[:10],
        "--env-file",
        str(env_file),
        "-f",
        str(compose),
        "-f",
        str(override),
    ]
    ids = []
    try:
        for attempt in range(2):
            run(
                cmd
                + [
                    "up",
                    "--force-recreate",
                    "--abort-on-container-exit",
                    "--exit-code-from",
                    "data-collection",
                ],
                env=env,
                cwd=work,
            )
            cid = run(cmd + ["ps", "-aq", "data-collection"], env=env, cwd=work)
            ids.append(cid)
            info = json.loads(run(["docker", "inspect", cid], env=env, cwd=work))[0]
            assert info["State"]["ExitCode"] == 0
            assert info["HostConfig"]["NetworkMode"] == "none"
            assert info["HostConfig"]["PidMode"] != "host"
            assert not info["HostConfig"]["Privileged"]
            assert info["HostConfig"]["ReadonlyRootfs"]
            assert {
                v["Destination"]: not v["RW"] for v in info["Mounts"] if v["Type"] == "bind"
            } == EXPECTED
            db = data / "episodes/mount-fixture/fixture.db3"
            assert db.stat().st_uid == os.getuid()
            with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
                assert conn.execute("PRAGMA quick_check").fetchone() == ("ok",)
                assert conn.execute("SELECT COUNT(*) FROM fixture").fetchone()[0] == attempt + 1
        assert ids[0] != ids[1]
    finally:
        run(cmd + ["down", "--timeout", "30"], env=env, cwd=work)
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
        assert conn.execute("SELECT COUNT(*) FROM fixture").fetchone()[0] == 2
    result = {
        "schema": "sojourner_portable_mount_fixture_v1",
        "passed": True,
        "compose_sha256": hashlib.sha256(compose.read_bytes()).hexdigest(),
        "env_example_sha256": hashlib.sha256(example.read_bytes()).hexdigest(),
        "bind_read_only": EXPECTED,
        "root_read_only": True,
        "host_owner_matches": True,
        "host_sqlite_direct_open": True,
        "rows_after_recreate": 2,
        "rows_after_down": 2,
        "distinct_containers": True,
        "fixture_scope": "synthetic SQLite and RO writes; not a real recorder or hardware test",
        "isolation": "network=none, default private PID, no real credentials/devices",
    }
    (work / "PUBLIC_RECEIPT.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

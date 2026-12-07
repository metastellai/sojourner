"""Verify byte-pinned CRUZR field sources without importing any runtime code."""

import csv
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLOCKED = {".so", ".deb", ".whl", ".zip", ".gz", ".db3", ".bin", ".pt", ".ckpt", ".pem", ".key"}
CREDENTIAL_NAMES = {".env", "operator.key", "chrony.keys", "id_ed25519", "id_rsa"}


def main():
    with (ROOT / "real_robot/SOURCE_ORIGIN.tsv").open() as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    seen = set()
    for row in rows:
        relative = Path(row["repository_path"])
        path = ROOT / relative
        if (
            not path.resolve().is_relative_to(ROOT / "real_robot")
            or relative in seen
            or path.name in CREDENTIAL_NAMES
            or path.suffix in BLOCKED
        ):
            raise SystemExit(f"Unexpected field source path: {relative}")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != row["sha256"]:
            raise SystemExit(f"Field source hash changed: {relative}")
        seen.add(relative)
    print(f"Verified {len(seen)} field source files")


if __name__ == "__main__":
    main()

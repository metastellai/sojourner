"""Read only the position and velocity bounds in the approved model ZIP."""

from dataclasses import dataclass
import hashlib
import math
from pathlib import Path
import xml.etree.ElementTree as ET
from zipfile import ZipFile

MODEL = "06083544f182b9336ad6f40040a5a79955c19897cb0b78d9f597888dce0c2fa0"
MEMBER = "cruzr_s2_description/urdf/cruzr_s2_v1/cruzr_s2_v1.urdf"
LIMIT_POLICY = "仅按 URDF 位置/速度限位，加速度未约束"


@dataclass(frozen=True)
class JointLimit:
    lower: float
    upper: float
    velocity: float | None

    def contains(self, value: float) -> bool:
        return math.isfinite(value) and self.lower <= value <= self.upper


def read_limits(archive: Path) -> dict[str, JointLimit]:
    with ZipFile(archive) as model:
        entries = [item for item in model.infolist() if item.filename == MEMBER]
        if len(entries) != 1:
            raise ValueError("Approved URDF must occur exactly once in the ZIP")
        raw = model.read(entries[0])
    if hashlib.sha256(raw).hexdigest() != MODEL:
        raise ValueError("Approved URDF digest mismatch")
    limits = {}
    for joint in ET.fromstring(raw).findall("joint"):
        spec = joint.find("limit")
        if spec is None or "lower" not in spec.attrib or "upper" not in spec.attrib:
            continue
        name = joint.attrib["name"]
        lower, upper = float(spec.attrib["lower"]), float(spec.attrib["upper"])
        velocity = float(spec.get("velocity", "0"))
        if (name in limits or not all(map(math.isfinite, (lower, upper, velocity)))
                or lower > upper or velocity < 0):
            raise ValueError(f"Invalid approved URDF limit: {name}")
        limits[name] = JointLimit(lower, upper, velocity or None)
    return limits


def cpp_table(limits: dict[str, JointLimit]) -> str:
    """Represent an unspecified velocity explicitly, with no default limit."""
    rows = []
    for name, spec in sorted(limits.items()):
        velocity = f"{spec.velocity!r}" if spec.velocity is not None else "std::nullopt"
        rows.append(f'    {{"{name}", {spec.lower!r}, {spec.upper!r}, {velocity}}},')
    return "\n".join([
        f"// Generated from the approved URDF SHA256 {MODEL}.",
        "#pragma once", "#include <optional>", "#include <string_view>",
        "struct JointLimit { std::string_view name; double lower, upper; std::optional<double> velocity; };",
        "inline constexpr JointLimit urdf_limits[] = {", *rows, "};", "",
    ])

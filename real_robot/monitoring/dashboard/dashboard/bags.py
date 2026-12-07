"""Read-only ROS bag indexing, display time mapping and bounded curve queries."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache
import json
import math
from pathlib import Path
import sqlite3
from statistics import median

CAMERAS = ("stereo", "wrist_left", "wrist_right")
CAMERA_TOPICS = {name: f"/sensor/camera/{name}/color/raw" for name in CAMERAS}
GROUPS = ("left_arm", "right_arm", "head", "lifter", "waist")
FEEDBACK = ("/mc/whole_joint_states", "/mc/joint_states")
CURVES = {f"/mc/{group}/joint_command" for group in GROUPS} | set(FEEDBACK) | {
    "/ecat/left_grip/cmd", "/ecat/left_grip/state", "/ecat/right_grip/cmd", "/ecat/right_grip/state",
    "/sensor/imu/x86", "/sensor/imu/orin", "/mc/ft_states/L_hand_ft", "/mc/ft_states/R_hand_ft", "/mc/odom",
}


def read_json(path, fallback=None):
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError):
        return fallback


def database(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)


@dataclass(slots=True, frozen=True)
class Sample:
    pos: int
    wall: int
    database: Path
    message: int
    kind: str


def bag_files(episode):
    for folder in ("raw", "camera_raw"):
        for path in sorted((episode / folder).glob("*.db3")):
            if path.is_file() and path.resolve().is_relative_to(episode):
                yield path.resolve()


def version(episode):
    files = [episode / k for k in ("session.json", "receive_timing.jsonl", "camera_receive_timing.jsonl")]
    return tuple((p.name, p.stat().st_size, p.stat().st_mtime_ns, p.stat().st_ino)
                 for p in [*files, *bag_files(episode)] if p.is_file())


def containment(episode, path):
    path = path.resolve()
    if not path.is_relative_to(episode) or not path.is_file():
        raise FileNotFoundError(path.name)
    return path


@lru_cache(maxsize=3)
def index(episode, revision):
    del revision  # cache identity
    meta = read_json(episode / "session.json", {})
    verified = meta.get("clock_quality", {}).get("verified") is True
    clocks = {}
    notes = []
    for filename in ("receive_timing.jsonl", "camera_receive_timing.jsonl"):
        p = episode / filename
        if not p.is_file():
            notes.append(f"缺少 {filename}")
            continue
        with p.open() as lines:
            for line in lines:
                try:
                    topic, _, wall, mono, *_ = json.loads(line)
                    if topic in CURVES or topic in CAMERA_TOPICS.values():
                        k = (topic, int(wall))
                        clocks[k] = int(mono) if k not in clocks else None
                except (ValueError, TypeError):
                    notes.append(f"{filename} 有损坏记录")
                    break
    streams = defaultdict(list)
    counts = defaultdict(int)
    unaligned = set()
    for path in bag_files(episode):
        with closing(database(path)) as db:
            for key, topic, kind, serialization in db.execute("SELECT id,name,type,serialization_format FROM topics"):
                if topic not in CURVES and topic not in CAMERA_TOPICS.values():
                    continue
                if serialization != "cdr":
                    notes.append(f"{topic} 格式不可解码")
                    continue
                for mid, wall in db.execute("SELECT id,timestamp FROM messages WHERE topic_id=?", (key,)):
                    counts[topic] += 1
                    pos = clocks.get((topic, wall))
                    if pos is None:
                        unaligned.add(topic)
                        continue
                    streams[topic].append(Sample(pos, wall, path, mid, kind))
    for topic in unaligned:
        # A partial or absent sidecar cannot justify a joined clock.
        if streams[topic]:
            notes.append(f"{topic} 有 {counts[topic] - len(streams[topic])} 条无法定位时间")
            continue
        for path in bag_files(episode):
            with closing(database(path)) as db:
                for mid, wall, kind in db.execute(
                    "SELECT m.id,m.timestamp,t.type FROM messages m JOIN topics t ON m.topic_id=t.id WHERE t.name=?",
                    (topic,),
                ):
                    streams[topic].append(Sample(wall, wall, path, mid, kind))
    for rows in streams.values():
        rows.sort(key=lambda sample: sample.pos)
    common = [rows[0].pos for topic, rows in streams.items() if rows and topic not in unaligned]
    zero = min(common, default=0)
    clocks_by_topic = {topic: zero if verified and topic not in unaligned and zero else rows[0].pos
                       for topic, rows in streams.items() if rows}
    return meta, dict(streams), clocks_by_topic, verified, unaligned, list(dict.fromkeys(notes)), dict(counts)


def quality(rows, zero):
    if len(rows) < 2:
        return {"hz": None, "gaps": [], "gap_count": 0}
    deltas = [b.pos - a.pos for a, b in zip(rows, rows[1:]) if b.pos > a.pos]
    if not deltas:
        return {"hz": None, "gaps": [], "gap_count": 0}
    interval = median(deltas)
    gaps = [[(a.pos-zero)/1e9, (b.pos-zero)/1e9] for a,b in zip(rows, rows[1:])
            if b.pos - a.pos > max(interval * 4, 20_000_000)]
    return {"hz": round(1e9 / interval, 2), "gaps": gaps[:100], "gap_count": len(gaps)}


@lru_cache(maxsize=3)
def typestore(episode):
    from rosbags.typesys import Stores, get_types_from_msg, get_typestore
    store = get_typestore(Stores.ROS2_HUMBLE)
    definitions = {}
    for root in ("native_interfaces", "interfaces"):
        for path in sorted((episode / root).rglob("*.msg")):
            if not path.resolve().is_relative_to(episode):
                continue
            package = path.parent.parent.name
            kind = f"{package}/msg/{path.stem}"
            if kind in definitions or kind in store.types:
                continue
            definitions.update({k:v for k,v in get_types_from_msg(path.read_text(), kind).items()
                                if k not in definitions and k not in store.types})
    store.register(definitions)
    return store


def samples(episode, rows):
    from contextlib import ExitStack
    store = typestore(episode)
    with ExitStack() as stack:
        opened = {}
        for sample in rows:
            if sample.database not in opened:
                opened[sample.database] = stack.enter_context(closing(database(sample.database)))
            blob, = opened[sample.database].execute("SELECT data FROM messages WHERE id=?", (sample.message,)).fetchone()
            yield sample,store.deserialize_cdr(blob, sample.kind)


def label(value):
    if isinstance(value, str):
        return value
    return bytes(value.data)[:value.size].split(b"\0",1)[0].decode(errors="replace")


def values(topic, msg):
    if topic.endswith("/joint_command"):
        return {label(j.name): j.position for j in msg.joint_cmd if j.control_mode == 2}
    if topic in FEEDBACK:
        return dict(zip(map(label, msg.name),msg.position))
    if "_grip/" in topic:
        return {key: getattr(msg,key) for key in ("pos","position","force","vel","cur") if hasattr(msg,key)}
    if "/imu/" in topic:
        fields = [(key, getattr(msg,key)) for key in ("angular_velocity","linear_acceleration")]
    elif "/ft_states/" in topic:
        fields = [(key, getattr(msg.wrench,key)) for key in ("force","torque")]
    else:
        fields = [("position",msg.pose.pose.position),("linear",msg.twist.twist.linear),("angular",msg.twist.twist.angular)]
    return {f"{key}.{axis}":getattr(vector,axis) for key,vector in fields for axis in "xyz"}


def envelope(points, start, end, buckets):
    """Keep chronological first/min/max/last per display bin and break at gaps."""
    if not points:
        return []
    steps = [b[0]-a[0] for a,b in zip(points,points[1:]) if b[0]>a[0]]
    gap = max((median(steps)*4 if steps else 0), .02)
    width = max((end-start)/buckets, 1e-9)
    result = []
    active = []
    slot = -1
    def flush():
        if active:
            picks = {active[0],active[-1],min(active,key=lambda v:v[1]),max(active,key=lambda v:v[1])}
            result.extend(sorted(picks))
            active.clear()
    previous = None
    for t,y in points:
        n = min(buckets-1,max(0,int((t-start)/width)))
        separated = previous is not None and t-previous>gap
        if separated or n != slot:
            flush()
        if separated:
            result.append((t,None))
        active.append((t,y))
        previous,slot=t,n
    flush()
    return result


def series(episode, topic, start, end, pixels):
    _, streams, zero, verified, unaligned, _, _ = index(episode, version(episode))
    rows = streams.get(topic, [])
    origin = zero.get(topic,0)
    low = bisect_left(rows, origin+int(start*1e9), key=lambda s:s.pos)
    high = bisect_right(rows, origin+int(end*1e9), key=lambda s:s.pos)
    # Bound a single UI request; the browser can zoom for finer detail.
    if high-low > 160_000:
        raise ValueError("所选时间窗过大，请缩小范围")
    output = defaultdict(list)
    for sample,msg in samples(episode,rows[low:high]):
        for name,val in values(topic,msg).items():
            if math.isfinite(val):
                output[name].append(((sample.pos-origin)/1e9,float(val)))
    return {"topic":topic, "aligned":verified and topic not in unaligned,
            "series":{k:envelope(v,start,end,pixels) for k,v in output.items()}}

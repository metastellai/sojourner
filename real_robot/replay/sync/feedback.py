"""Parse passive JointState in the executor's clock domain."""
import math
from .session import Feedback, MAX_AGE_NS


def from_joint_state(msg,names,wall_ns,monotonic_ns):
    header=msg.header.stamp
    stamp=int(header.sec)*1_000_000_000+int(header.nanosec)
    age=wall_ns-stamp
    if stamp<=0 or not -5_000_000<=age<MAX_AGE_NS:
        return None
    given=tuple(msg.name)
    positions=tuple(msg.position)
    if len(given)!=len(positions) or len(set(given))!=len(given):
        return None
    values=dict(zip(given,positions,strict=True))
    if not all(name in values and math.isfinite(values[name]) for name in names):
        return None
    return Feedback(monotonic_ns-max(0,age),tuple(values[name] for name in names),True)

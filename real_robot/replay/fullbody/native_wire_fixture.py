"""Exercise native typed ROSA actions with a no-motion service simulator."""
from pathlib import Path
import json
import tempfile
import threading
import time

import numpy as np
import rosa
from mc_task_msgs.action import OutlineSdkPlay
from rosa.base._ActionType import to_string
from rosa.common import CancelResponse,GoalResponse
from sensor_msgs.msg import JointState
from real_robot.control.teleop_guard.urdf_limits import read_limits
from real_robot.replay.sync.feedback import from_joint_state
from real_robot.replay.sync.session import Feedback,ReplaySession

from real_robot.replay.sync.outline_format import ACTION_NAME
from fullbody_outline import GROUPS,GripTrack,IsolatedFullBodyAction
JOINTS=tuple(n for names in GROUPS.values() for n in names)
from real_robot.replay.sync.rosa_outline import IsolatedOutline


def run():
    assert {p.name for p in Path("/sys/class/net").iterdir()} == {"lo"}
    limits=read_limits(Path("/fixture/pinned_urdf_fixture.zip"))
    q=tuple((limits[n].lower+limits[n].upper)/2 for n in JOINTS)
    seen = {}
    halt = threading.Event()
    cancel = threading.Event()
    rosa.init()
    server_node = rosa.Node("cruzr_outline_lab_server")
    client_node = rosa.Node("cruzr_outline_lab_client")

    def received(goal, request):
        motion = json.loads(Path(request.motion_file_path).read_text())
        assert request.robot == "utars" and request.loop_num == 1
        assert set(motion)==set(GROUPS)|{"left_grip","right_grip","robot","source"}
        assert [len(motion[g][0]["q"]) for g in GROUPS]==[7,7,2,1,3]
        assert motion["right_grip"][0]["q"][5:8]==[.05,20.,35.]
        seen["server_goal"] = goal
        return GoalResponse.ACCEPT_AND_EXECUTE

    def stopping(handle):
        seen["cancel_goal"] = to_string(handle.get_goal_id())
        cancel.set()
        return CancelResponse.ACCEPT

    def accepted(handle):
        result = OutlineSdkPlay.Result()
        if cancel.wait(3):
            goal = seen["server_goal"]
            for _ in range(100):
                if server.is_canceling(goal):
                    break
                time.sleep(.01)
            handle.canceled(result)
        else:
            handle.abort(result)

    writer = server_node.create_writer(JointState,"/_cruzr_qualification/mc/joint_states")
    latest = []
    def feedback(msg):
        sample=from_joint_state(msg,JOINTS,time.time_ns(),time.monotonic_ns())
        if sample:
            latest[:] = [sample]
    client_node.create_reader(JointState,"/_cruzr_qualification/mc/joint_states",feedback)
    def publish_feedback():
        msg=JointState()
        for name,value in zip(JOINTS,q):
            msg.name.append(name)
            msg.position.append(value)
        stamp=time.time_ns()
        msg.header.stamp.sec,msg.header.stamp.nanosec=divmod(stamp,1_000_000_000)
        writer.write(msg)
        time.sleep(.03)

    server = server_node.create_action_server(OutlineSdkPlay,"/_cruzr_qualification"+ACTION_NAME,
                                             received,stopping,accepted)
    def pump(node):
        while not halt.is_set() and rosa.ok():
            rosa.spin_once(node,10)
    threads = [threading.Thread(target=pump,args=(n,),daemon=True) for n in (server_node,client_node)]
    for thread in threads:
        thread.start()
    try:
        with tempfile.TemporaryDirectory() as temp:
            adapter = IsolatedOutline(client_node,Path(temp))
            assert adapter.ready()
            for _ in range(30):
                publish_feedback()
                if latest and 0 <= time.monotonic_ns()-latest[0].sample_ns < 80_000_000:
                    break
            assert latest, "passive joint state did not arrive"
            profile={"init":0,"mode":0,"stop":0,"reset":0,"homing":0,"pos":.05,"vel":20.,"force":35.,"cur":0.}
            grip=GripTrack((0.,),(profile,),profile)
            full=IsolatedFullBodyAction(adapter,temp,.1,tuple(GROUPS),dict.fromkeys(("left_grip","right_grip"),grip))
            loop=ReplaySession(full,names=JOINTS,limits=tuple(limits[name] for name in JOINTS),
                               times=np.array([0.,.1]),targets=np.array([q,q]),
                               media_offset=0.,recorded_duration=.1,hz=200)
            initial=latest[0]
            loop.start(time.monotonic_ns(),initial,q)
            assert loop.phase=="running"
            publish_feedback()
            sample=latest[0]
            loop.feedback(time.monotonic_ns(),sample)
            loop.stop(time.monotonic_ns())
            result = adapter.result(loop.goal)
            assert result and result.goal == loop.goal and result.state == "cancelled"
            assert seen["server_goal"] == seen["cancel_goal"]
            loop.result(time.monotonic_ns(),result)
            for _ in range(20):
                publish_feedback()
                sample=latest[0]
                loop.feedback(time.monotonic_ns(),sample)
                if loop.phase=="stopped":
                    break
            assert loop.phase=="stopped"
            print(json.dumps({"transport":"native ROSA 2.2.11","server":"simulated","groups":list(GROUPS)+["left_grip","right_grip"],
                              "matching_goal":loop.goal,"cancel_ack":loop.cancel_ack,"terminal":result.state,
                              "feedback":"passive native JointState"}),flush=True)
    finally:
        halt.set()
        for thread in threads:
            thread.join(1)
        rosa.shutdown()


if __name__ == "__main__":
    run()

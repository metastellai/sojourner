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
from .feedback import from_joint_state
from .session import Feedback,ReplaySession

from .outline_format import ACTION_NAME,ARMS
from .rosa_outline import IsolatedOutline


def run():
    assert {p.name for p in Path("/sys/class/net").iterdir()} == {"lo"}
    limits=read_limits(Path("/fixture/pinned_urdf_fixture.zip"))
    seen = {}
    halt = threading.Event()
    cancel = threading.Event()
    rosa.init()
    server_node = rosa.Node("cruzr_outline_lab_server")
    client_node = rosa.Node("cruzr_outline_lab_client")

    def received(goal, request):
        motion = json.loads(Path(request.motion_file_path).read_text())
        assert request.robot == "utars" and request.loop_num == 1
        assert motion["left_arm"][0]["q"] == [0.]*7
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
        sample=from_joint_state(msg,ARMS,time.time_ns(),time.monotonic_ns())
        if sample:
            latest[:] = [sample]
    client_node.create_reader(JointState,"/_cruzr_qualification/mc/joint_states",feedback)
    def publish_feedback():
        msg=JointState()
        for name in ARMS:
            msg.name.append(name)
            msg.position.append(0.)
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
            loop=ReplaySession(adapter,names=ARMS,limits=tuple(limits[name] for name in ARMS),
                               times=np.array([0.,.1]),targets=np.zeros((2,len(ARMS))),
                               media_offset=0.,recorded_duration=.05,hz=200)
            initial=latest[0]
            loop.start(time.monotonic_ns(),initial,(0.,)*len(ARMS))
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
            print(json.dumps({"transport":"native ROSA 2.2.11","server":"simulated",
                              "matching_goal":loop.goal,"cancel_ack":loop.cancel_ack,"terminal":result.state,
                              "feedback":"passive native JointState"}),flush=True)
    finally:
        halt.set()
        for thread in threads:
            thread.join(1)
        rosa.shutdown()


if __name__ == "__main__":
    run()

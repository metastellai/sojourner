"""Native ROSA OutlineSdkPlay protocol shared with the qualified lab fixture."""
from pathlib import Path
import time

from .outline_format import ACTION_NAME, save_motion
from .session import Result


class OutlineTransport:
    def __init__(self, node, output, endpoint):
        from mc_task_msgs.action import OutlineSdkPlay
        from rosa.base._ActionName import ActionName

        self.goal_id = None
        self.output = output
        self.types = OutlineSdkPlay.Impl
        self.goal_service = node.create_client(self.types.SendGoalService,ActionName.goal_service_name(endpoint))
        self.cancel_service = node.create_client(self.types.CancelGoalService,ActionName.cancel_service_name(endpoint))
        self.result_service = node.create_client(self.types.GetResultService,ActionName.result_service_name(endpoint))

    @staticmethod
    def set_uuid(holder,goal):
        for i,byte in enumerate(bytes.fromhex(goal)):
            holder.uuid[i] = byte

    def availability(self):
        return {name:bool(client.wait_service(1000)) for name,client in
                (("send_goal",self.goal_service),("cancel_goal",self.cancel_service),("get_result",self.result_service))}

    def ready(self):
        return all(self.availability().values())

    def submit(self,goal,times,targets,names):
        if self.goal_id is not None:
            raise RuntimeError("one native goal per adapter")
        file = self.output/(goal+".json")
        save_motion(file,goal,times,targets,names)
        return self.submit_file(goal,file)

    def submit_file(self,goal,file):
        if self.goal_id is not None:
            raise RuntimeError("one native goal per adapter")
        request = self.types.SendGoalService.Request()
        self.set_uuid(request.goal_id,goal)
        request.goal.robot = "utars"
        request.goal.motion_file_path = str(file)
        request.goal.loop_num = 1
        self.goal_id = goal
        response = self.goal_service.call_sync(request,1)
        if response is None:
            # Preserve the UUID for result lookup and an explicit operator stop.
            return None
        if not response.accepted:
            raise RuntimeError("goal rejected")
        # Converted server receipt time belongs to the same lab host clock.
        stamp = response.stamp.sec*1_000_000_000+response.stamp.nanosec
        return time.monotonic_ns()-(time.time_ns()-stamp)

    def cancel(self,goal):
        if goal != self.goal_id:
            return False
        request = self.types.CancelGoalService.Request()
        self.set_uuid(request.goal_info.goal_id,goal)
        response = self.cancel_service.call_sync(request,1)
        return (response is not None and response.return_code == 0
                and any(bytes(item.goal_id.uuid).hex() == goal for item in response.goals_canceling))

    def result(self,goal):
        if goal != self.goal_id:
            return None
        request = self.types.GetResultService.Request()
        self.set_uuid(request.goal_id,goal)
        response = self.result_service.call_sync(request,1)
        if response is None:
            return None
        state = {4:"succeeded",5:"cancelled",6:"aborted"}.get(response.status)
        return Result(goal,state,response.result.is_finished) if state else None

    def observe_result(self,goal,deliver):
        import threading
        if goal != self.goal_id:
            raise ValueError("wrong native goal")
        ready=threading.Event()
        request=self.types.GetResultService.Request()
        self.set_uuid(request.goal_id,goal)
        def receive(*_):
            if not ready.wait(.5):
                return
            response=self.result_service.get_result(future)
            if response is None:
                return
            state={4:"succeeded",5:"cancelled",6:"aborted"}.get(response.status)
            if state:
                deliver(Result(goal,state,response.result.is_finished))
        future=self.result_service.call_async(request,receive)
        ready.set()


class IsolatedOutline(OutlineTransport):
    def __init__(self,node,output):
        if {p.name for p in Path("/sys/class/net").iterdir()}!={"lo"}:
            raise RuntimeError("private loopback lab required")
        super().__init__(node,output,"/_cruzr_qualification"+ACTION_NAME)

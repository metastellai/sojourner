"""Actual ROS2 subscriptions for native action preflight. Creates no publishers."""
import time
from rclpy.qos import qos_profile_sensor_data, QoSProfile, ReliabilityPolicy, DurabilityPolicy
from mc_task_msgs.msg import RobotCommand
from mc_state_msgs.msg import ActuatorState
from sensor_msgs.msg import JointState
from action_msgs.msg import GoalStatusArray
from execution_observation import Observation, GROUPS, known_goals


class NativeObserver:
    def __init__(self, node, contract):
        self.node, self.contract = node, contract
        self.state = Observation()
        self.subscriptions = []
        latest = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT,
                            durability=DurabilityPolicy.VOLATILE)
        for group in GROUPS:
            def callback(m, group=group):
                stamp = m.header.stamp.sec*10**9+m.header.stamp.nanosec
                self.state.command(group, [j.name for j in m.joint_cmd],
                                   [j.position for j in m.joint_cmd], [j.control_mode for j in m.joint_cmd],
                                   stamp, time.monotonic_ns(), node.get_clock().now().nanoseconds)
            self.subscriptions.append(node.create_subscription(RobotCommand,
                '/mc/'+group+'/joint_command', callback, latest))
        def feedback(m):
            self.state.feedback(m.name, m.position, m.header.stamp.sec*10**9+m.header.stamp.nanosec,
                                time.monotonic_ns(), node.get_clock().now().nanoseconds)
        self.subscriptions.append(node.create_subscription(JointState, '/mc/whole_joint_states',
                                                           feedback, latest))
        def actuators(m):
            self.state.actuator([a.name for a in m.act_item], [a.current for a in m.act_item],
                                [a.error_code for a in m.act_item],
                                m.header.stamp.sec*10**9+m.header.stamp.nanosec,
                                time.monotonic_ns(), node.get_clock().now().nanoseconds)
        self.subscriptions.append(node.create_subscription(ActuatorState, '/mc/actuator_state', actuators, latest))
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                         durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.gripper_protocol_available = False
        try:
            from ecat_task_msgs.msg import GripCmd, GripStatus
            from native_gripper_codec import FIELDS
            for side in ('left', 'right'):
                name = side+'_gripper'
                def command(m, name=name):
                    self.state.grip_command(name, {k:getattr(m,k) for k in FIELDS},
                        m.header.stamp.sec*10**9+m.header.stamp.nanosec,
                        time.monotonic_ns(), node.get_clock().now().nanoseconds)
                def status(m, name=name):
                    self.state.grip_state(name, {k:getattr(m,k) for k in
                        ['init_state','grip_state','error_code','homed','pos','vel','cur']},
                        m.header.stamp.sec*10**9+m.header.stamp.nanosec,
                        time.monotonic_ns(), node.get_clock().now().nanoseconds)
                self.subscriptions.append(node.create_subscription(GripCmd, '/ecat/'+side+'_grip/cmd', command, latest))
                self.subscriptions.append(node.create_subscription(GripStatus, '/ecat/'+side+'_grip/state', status, latest))
            self.gripper_protocol_available = True
        except ImportError:
            pass  # Arm-only inspection remains available; full22 cannot be prepared.
        self.goal_maps = {'/mc/manipulation/action': None, '/mc/action/outline_sdk_play': None}
        for endpoint in self.goal_maps:
            def goals(m, endpoint=endpoint):
                self.goal_maps[endpoint] = {bytes(s.goal_info.goal_id.uuid).hex(): s.status for s in m.status_list}
                self.state.goals = known_goals(self.goal_maps)
            self.subscriptions.append(node.create_subscription(GoalStatusArray,
                endpoint+'/_action/status', goals, qos))

    def snapshot(self):
        counts = {e: self.node.count_publishers(e+'/_action/status') for e in self.goal_maps}
        result = self.state.snapshot(time.monotonic_ns(), self.node.get_clock().now().nanoseconds,
                                     1 if all(n == 1 for n in counts.values()) else 0, self.contract)
        observed = all(v is not None for v in self.goal_maps.values())
        result['goal_status_observed'] = observed
        result['ready'] = result['ready'] and observed
        result['gripper_command_publisher_counts'] = {side:self.node.count_publishers('/ecat/'+side+'_grip/cmd') for side in ('left','right')}
        result['gripper_ready'] = (result['gripper_ready'] and self.gripper_protocol_available
                                    and all(n == 1 for n in result['gripper_command_publisher_counts'].values()))
        result['goal_publisher_counts'] = counts
        result['active_goal_ids_by_endpoint'] = {e: None if v is None else [k for k, s in v.items() if s in (1, 2, 3)]
                                                 for e, v in self.goal_maps.items()}
        return result

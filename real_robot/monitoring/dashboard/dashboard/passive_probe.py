"""Short-lived DDS subscriber for four small, read-only status topics."""
import base64
import json
import math
import time

import rclpy
from emb_task_msgs.msg import BatteryState
from rclpy.qos import qos_profile_sensor_data
from sensor_task_msgs.msg import SensorFPS

CAMERAS={**{name:f"/sensor/camera/{name}/color/raw/fps" for name in ("wrist_left","wrist_right")},
         **{name:f"/sensor/camera/{name}/image/raw/fps" for name in ("stereo_left","stereo_right")}}


def main():
    rclpy.init()
    node=rclpy.create_node("cruzr_dashboard_passive_status",enable_rosout=False,start_parameter_services=False)
    values={"fps":{}}
    def battery(message):
        if 0<len(message)<=4096:
            values["battery_cdr"]=base64.b64encode(message).decode("ascii")
    node.create_subscription(BatteryState,"/emb/battery_state",battery,qos_profile_sensor_data,raw=True)
    for camera,topic in CAMERAS.items():
        def fps(message,name=camera):
            if math.isfinite(message.real_fps):
                values["fps"][name]=message.real_fps
        node.create_subscription(SensorFPS,topic,fps,qos_profile_sensor_data)
    try:
        until=time.monotonic()+3.4
        while time.monotonic()<until and (len(values["fps"])<len(CAMERAS) or "battery_cdr" not in values):
            rclpy.spin_once(node,timeout_sec=.15)
        print(json.dumps(values,allow_nan=False))
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__=="__main__":
    main()

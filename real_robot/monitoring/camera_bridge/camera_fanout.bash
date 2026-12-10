#!/usr/bin/env bash
set -eo pipefail
source /opt/ros/humble/setup.bash
source /home/ubuntu/xyw/data/processed/cruzr_s2_ros2_interfaces_humble_20260819/install/setup.bash
set -u
export ROS_DOMAIN_ID=0
export ROS_LOCALHOST_ONLY=0
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export FASTRTPS_DEFAULT_PROFILES_FILE=/home/ubuntu/xyw/openpi/examples/cruzr_s2/real_robot_deployment/config/fastdds_robot.xml
unset RMW_FASTRTPS_USE_QOS_FROM_XML
cd /home/ubuntu/miaoyi/cruzr_s2_teleop_guard
exec /home/ubuntu/xyw/openpi/venv/ros/bin/python real_robot/ops/camera_fanout.py

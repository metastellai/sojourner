#!/bin/bash
# 手动入口：调好升降架后进入遥操。
exec "$(dirname "$0")/ready_lifter.sh" teleop

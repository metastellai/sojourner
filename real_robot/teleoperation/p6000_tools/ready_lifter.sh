#!/bin/bash
# auto_task 下用厂商 WaistMotion(pitch=-1.5708) 把升降架弯下且上身直立，再切回参数指定的模式（默认 teleop）。
set -euo pipefail
cd "$(dirname "$0")"
back="${1:-teleop}"
export LD_LIBRARY_PATH=$HOME/sino_sim_lab/.deps/cruzr_cc_sdk/cc_api_client_lib/amd64/lib
eval "$(python3 -c "
import json,shlex;d=json.load(open('/home/ubuntu/sino_sim_lab/.deps/cruzr_connection.json'))
for k in ('SINO_CRUZR_CC_ADDRESS','SINO_CRUZR_API_ID','SINO_CRUZR_TOKEN_FILE'): print('export %s=%s'%(k,shlex.quote(d[k])))")"
timeout 30 ./switch_mode auto_task
sleep 6
rc=0
timeout 70 ./cc_skill A000031 '{"pitch": -1.5708}' || rc=$?
timeout 30 ./switch_mode "$back"
exit $rc

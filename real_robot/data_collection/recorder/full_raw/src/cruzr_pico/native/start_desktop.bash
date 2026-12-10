#!/bin/bash
export CHROME_DEVEL_SANDBOX=/opt/ubt-remote-control/chrome-sandbox
exec /home/ubuntu/miaoyi/ubt-remote-control-vendor-so/ubt-remote-control --disable-gpu "$@"

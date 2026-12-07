"""Wait for the robot-facing IPv4 address before creating the DDS participant."""
import json
import subprocess
import time

address = '192.168.11.250'
deadline = time.monotonic() + 50
while time.monotonic() < deadline:
    interfaces = json.loads(subprocess.check_output(
        ['ip', '-j', '-4', 'address', 'show'], text=True, timeout=3))
    if any(item.get('local') == address
           for interface in interfaces for item in interface.get('addr_info', [])):
        print('Robot-facing network address is ready.', flush=True)
        break
    time.sleep(1)
else:
    raise SystemExit('Robot-facing IPv4 address unavailable; recorder will retry.')

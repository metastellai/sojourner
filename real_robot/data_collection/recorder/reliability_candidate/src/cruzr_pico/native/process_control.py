"""Confirm the exact native RPC worker exits; RPC client teardown never proves task cancellation."""
import json
import subprocess

CODE = r'''
import json,os,select,signal,sys
from pathlib import Path
script,session,goal,terminate=sys.argv[1:]
def matches(pid):
 try:
  args=[s.decode() for s in Path('/proc',str(pid),'cmdline').read_bytes().split(bytes([0])) if s]
  return (len(args)>1 and args[1]==script
          and '--session' in args and args[args.index('--session')+1]==session
          and '--goal-id' in args and args[args.index('--goal-id')+1]==goal)
 except (OSError,UnicodeError,ValueError,IndexError):return False
def scan():return [int(p.name) for p in Path('/proc').iterdir() if p.name.isdigit() and matches(int(p.name))]
forced=[]
if terminate=='1':
 for pid in scan():
  try:fd=os.pidfd_open(pid)
  except ProcessLookupError:continue
  try:
   if not matches(pid):continue
   poll=select.poll();poll.register(fd,select.POLLIN)
   try:signal.pidfd_send_signal(fd,signal.SIGTERM)
   except ProcessLookupError:continue
   if not poll.poll(1500):
    forced.append(pid)
    try:signal.pidfd_send_signal(fd,signal.SIGKILL)
    except ProcessLookupError:pass
    poll.poll(500)
  finally:os.close(fd)
remaining=scan()
print(json.dumps({'session':session,'goal_id':goal,'remaining':remaining,'forced':forced}))
'''


def finish_worker(script, session, goal_id, terminate):
    r = subprocess.run(['docker', 'exec', '-u', '0', 'walker-ros.ros2-1', 'python3', '-c', CODE,
                        str(script), session, goal_id, '1' if terminate else '0'],
                       capture_output=True, text=True, timeout=4)
    if r.returncode:
        raise RuntimeError('Native worker exit inspection failed: '+r.stderr[-400:])
    value = json.loads(r.stdout)
    if value.get('session') != session or value.get('goal_id') != goal_id or value.get('remaining'):
        raise RuntimeError('Native container worker still present')
    return value

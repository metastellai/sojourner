import asyncio,types,unittest
from backend_input_guard import wrap_server
class Guard(unittest.TestCase):
 def setUp(self):
  self.valid=False;self.calls=[];calls=self.calls
  class Server:
   def __init__(s):s.publisher=types.SimpleNamespace(is_running=False);s.collect_msg={'type':'collect','content':{'operation_type':1}}
   def collect(s,m):
    op=m['content']['operation_type'];calls.append(('collect',op))
    if op==2:s.start_publisher()
    else:s.publisher.is_running=False
   def start_publisher(s):calls.append(('publisher_start',));s.publisher.is_running=True
   async def _broadcast_publisher_states(s):
    if not s.publisher.is_running:s.collect_msg['content']['operation_type']=2;s.collect(s.collect_msg)
  wrap_server(Server,lambda:self.valid,types.SimpleNamespace(warning=lambda _:None));self.server=Server()
 def test_online_device_never_automatically_starts_even_with_permission(self):
  for state in [False,True]:self.valid=state;asyncio.run(self.server._broadcast_publisher_states());self.assertFalse(self.server.publisher.is_running);self.assertEqual(self.calls,[]);self.assertEqual(self.server.collect_msg['content']['operation_type'],1)
 def test_manual_start_requires_permission(self):
  self.server.collect({'content':{'operation_type':2}});self.assertEqual(self.calls,[])
  self.valid=True;self.server.collect({'content':{'operation_type':2}});self.assertTrue(self.server.publisher.is_running)
 def test_direct_publisher_entry_cannot_bypass_permission(self):
  self.server.start_publisher();self.assertEqual(self.calls,[]);self.assertFalse(self.server.publisher.is_running)
 def test_permission_loss_stops_and_cannot_auto_restart(self):
  self.valid=True;self.server.collect({'content':{'operation_type':2}});self.valid=False;asyncio.run(self.server._broadcast_publisher_states());self.assertFalse(self.server.publisher.is_running);self.assertEqual(self.calls[-1],('collect',1))
 def test_stop_always_allowed(self):
  self.server.publisher.is_running=True;self.server.collect({'content':{'operation_type':1}});self.assertFalse(self.server.publisher.is_running)
if __name__=='__main__':unittest.main()

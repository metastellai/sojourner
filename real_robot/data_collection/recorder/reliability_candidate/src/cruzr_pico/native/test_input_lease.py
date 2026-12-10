import json,tempfile,unittest
from pathlib import Path
from input_lease import confirm,read_lease,revoke,TTL_NS
class InputLease(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'lease.json';self.now=1_000_000_000;self.session='a'*32;self.reply={'ready':True,'backend':'native_manipulation','controller':'manipulation_controller','session':self.session}
 def tearDown(self):self.tmp.cleanup()
 def start(self):confirm(self.reply,'start',path=self.path,now_ns=self.now,boot='boot')
 def test_start_requires_sdk_ready_and_correct_identity(self):
  for key,value in [('ready',False),('controller','sdk_controller'),('backend','own_ik')]:
   with self.assertRaises(RuntimeError):confirm({**self.reply,key:value},'start',path=self.path,now_ns=self.now,boot='boot')
  self.assertFalse(self.path.exists());self.start();self.assertEqual(read_lease(self.path,now_ns=self.now,boot='boot')['session'],self.session)
 def test_expiry_boot_change_and_backward_clock_rejected(self):
  self.start();self.assertIsNone(read_lease(self.path,now_ns=self.now+TTL_NS,boot='boot'));self.assertIsNone(read_lease(self.path,now_ns=self.now,boot='other'));self.assertIsNone(read_lease(self.path,now_ns=self.now-1,boot='boot'))
 def test_status_is_readonly_and_expired_heartbeat_cannot_revive(self):
  self.start();before=self.path.read_bytes();confirm(self.reply,'status',path=self.path);self.assertEqual(before,self.path.read_bytes())
  with self.assertRaises(RuntimeError):confirm(self.reply,'heartbeat',self.session,self.path,now_ns=self.now+TTL_NS,boot='boot')
 def test_other_session_cannot_renew_or_revoke(self):
  self.start();revoke('b'*32,self.path);self.assertTrue(self.path.exists())
  with self.assertRaises(RuntimeError):confirm({**self.reply,'session':'b'*32},'heartbeat','b'*32,self.path,now_ns=self.now,boot='boot')
  self.assertEqual(read_lease(self.path,now_ns=self.now,boot='boot')['session'],self.session)
 def test_matching_heartbeat_and_stop(self):
  self.start();confirm(self.reply,'heartbeat',self.session,self.path,now_ns=self.now+1,boot='boot');self.assertEqual(json.loads(self.path.read_text())['issued_monotonic_ns'],self.now+1);revoke(self.session,self.path);self.assertFalse(self.path.exists())
if __name__=='__main__':unittest.main()

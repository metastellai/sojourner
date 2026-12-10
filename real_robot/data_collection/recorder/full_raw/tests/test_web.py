import fcntl
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from cruzr_pico.web import Console, handler_for


class WebTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)/'episodes';self.c=Console(self.root)
    def tearDown(self):self.c.executor.shutdown();self.tmp.cleanup()

    def test_one_operator_and_expiration(self):
        a,_=self.c.client(None);b,_=self.c.client(None);self.c.claim(a)
        with self.assertRaises(ValueError):self.c.claim(b)
        self.c.owner_until=time.monotonic()-1;self.c.claim(b)
        with self.assertRaises(ValueError):self.c.authorize(a)

    def test_stale_is_unknown(self):
        (self.root/'status.json').write_text(json.dumps({'phase':'recording','updated_wall_ns':1}))
        self.assertEqual(self.c.status(None)['recorder']['phase'],'unknown')

    def test_shared_activity_lock(self):
        with (self.root/'.activity.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            with self.assertRaises(ValueError):
                with self.c.exclusive():pass

    def test_mobile_recording_cannot_silently_use_legacy_upper_body_plan(self):
        name='teleop_20261113_120000_abcdef12';episode=self.root/name;episode.mkdir()
        (episode/'session.json').write_text(json.dumps({'schema':'cruzr_teleop_blackbox_v1','session':name,
            'capture_training_contract':{'schema':'cruzr_capture_training_v3_native_base'}}))
        self.c.start_job('plan',name,.5)
        self.c.executor.submit(lambda:None).result(timeout=5)
        self.assertEqual(self.c.job['state'],'failed')
        self.assertIn('底盘',self.c.job['error'])

    def test_path_traversal_and_symlink(self):
        with self.assertRaises(ValueError):self.c.episode('../anything')
        name='teleop_20261113_120000_abcdef12';(self.root/name).symlink_to(self.root.parent,target_is_directory=True)
        with self.assertRaises(ValueError):self.c.episode(name)

    def test_http_csrf_and_live_actions_fail_closed(self):
        server=ThreadingHTTPServer(('127.0.0.1',0),handler_for(self.c));thread=threading.Thread(target=server.serve_forever);thread.start()
        base='http://127.0.0.1:'+str(server.server_port)
        try:
            with urlopen(base+'/api/session') as r:cookie=r.headers['Set-Cookie'].split(';')[0];csrf=json.load(r)['csrf']
            def post(action,csrf_token=csrf):
                return urlopen(Request(base+'/api/control',data=json.dumps({'action':action}).encode(),headers={'Cookie':cookie,'X-CSRF-Token':csrf_token,'Content-Type':'application/json','Origin':base}))
            with self.assertRaises(HTTPError):post('claim','wrong')
            self.assertTrue(json.load(post('claim'))['ok'])
            with self.assertRaises(HTTPError):post('replay')
            self.assertIn(b'UBTECH',urlopen(base+'/').read())
        finally:server.shutdown();thread.join();server.server_close()

if __name__=='__main__':unittest.main()

"""Exercise the real nested start path without initializing ROS or opening bags."""
import ast
from contextlib import redirect_stdout
from io import StringIO
import json
import queue
from pathlib import Path
import textwrap
from types import SimpleNamespace
import time
import unittest

from cruzr_pico.recording.rejection_log import log_start_rejection


class StartRejectionTests(unittest.TestCase):
    def test_low_disk_after_identity_warns_without_rejecting_capture(self):
        source=Path(__file__).parents[1]/'src/cruzr_pico/recording/teleop_blackbox.py'
        main=next(n for n in ast.parse(source.read_text()).body if isinstance(n,ast.FunctionDef)and n.name=='main')
        fn=next(n for n in main.body if isinstance(n,ast.FunctionDef)and n.name=='complete_start')
        fn.body=[ast.copy_location(ast.Global(names=n.names),n)if isinstance(n,ast.Nonlocal)else n for n in fn.body]
        class AfterDisk(Exception):pass
        def following_check():raise AfterDisk()
        from unittest.mock import Mock
        rejected=Mock(return_value=False)
        env={'time':time,'json':json,'args':SimpleNamespace(probe_seconds=0),'isolated':False,
             'root':Path('/unused'),'shutil':SimpleNamespace(disk_usage=lambda root:SimpleNamespace(free=1)),
             'errors':{},'blocked_until':0,'reject_start':rejected,'startup_unready':following_check}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[fn],type_ignores=[])),str(source),'exec'),env)
        request=SimpleNamespace(reason='pico_b_button',dataset=None,started=time.monotonic())
        with redirect_stdout(StringIO()):
            with self.assertRaises(AfterDisk):env['complete_start'](request,{'verified':True})
        rejected.assert_not_called();self.assertIn('disk_reserve_warning',env['errors']);self.assertEqual(env['blocked_until'],0)

    def test_input_gap_during_identity_rejects_even_if_input_recovers(self):
        source=Path(__file__).parents[1]/'src/cruzr_pico/recording/teleop_blackbox.py'
        main=next(n for n in ast.parse(source.read_text()).body if isinstance(n,ast.FunctionDef) and n.name=='main')
        fn=next(n for n in main.body if isinstance(n,ast.FunctionDef) and n.name=='service_pending_start')
        wrapper="""def exercise(request):
    pending_start=request
    enabled=True
    last_button_receive=96
"""
        wrapper+=textwrap.indent(ast.unparse(fn),'    ')+'\n'
        wrapper+='    service_pending_start()\n    assert pending_start is request\n    last_button_receive=100\n    request.identity.done=lambda:True\n    service_pending_start()\n    assert pending_start is None\n    return request.reply.get_nowait()\n'
        errors={}
        def reject(message, *, code, trigger):
            errors['start']=code
            return False
        identity=SimpleNamespace(done=lambda:False)
        req=SimpleNamespace(identity=identity,failure=None,input_source='same-source',
                            reason='pico_b_button',reply=queue.Queue())
        namespace={'args':SimpleNamespace(probe_seconds=0,input_timeout=3),
                   'isolated':False,'raw_input':SimpleNamespace(source='same-source'),
                   'time':SimpleNamespace(monotonic=lambda:100),'reject_start':reject,'errors':errors}
        exec(wrapper,namespace)
        self.assertEqual(namespace['exercise'](req), {'ok':False,'error':'input_stale'})

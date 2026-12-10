import copy
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src/cruzr_pico/recording'))
from segment_identity import snapshot,compare
from test_base_data import profile


class SegmentIdentityTests(unittest.TestCase):
    def test_every_segment_requests_fresh_begin_and_end(self):
        calls=[]
        def reader():calls.append(1);return profile()
        for _ in range(2):self.assertTrue(compare(snapshot(reader),snapshot(reader))['verified'])
        self.assertEqual(len(calls),4)
    def test_changed_source_cannot_be_declared_complete(self):
        p=profile();p['files']={'transmission':'a'};begin=snapshot(lambda:p)
        altered=copy.deepcopy(p);altered['files']['transmission']='b'
        self.assertFalse(compare(begin,snapshot(lambda:altered))['verified'])
    def test_failed_end_check_is_not_reused_from_begin(self):
        def failed():raise RuntimeError('unreachable')
        self.assertFalse(compare(snapshot(profile),snapshot(failed))['verified'])

if __name__=='__main__':unittest.main()

"""Exercise the release's raw-input qualification without IPC or hardware."""
import unittest

from input_channel import RawInputChannel, SPLIT_SCHEMA, SPLIT_BINARY


class SplitSourceChecks(unittest.TestCase):
    def test_factory_and_project_frames_are_distinct_and_match_status(self):
        status = {'schema': SPLIT_SCHEMA, 'backend_pid': 123, 'boot_id': 'boot',
                  'backend_start_ticks':'42','backend_sha256': SPLIT_BINARY,
                  'source_id': 'f'*32, 'mode': 'factory','project_session':None,
                  'right_b_masked':True}
        channel = object.__new__(RawInputChannel)
        channel.source, channel.mode, channel.project_session, channel.sequence = None,None,None,0
        channel.status_reader = lambda: status
        sample = {**status,'sequence':1,'monotonic_ns':1_000_000_000,'right_b':True}
        self.assertTrue(channel.accept(sample,(123,0,0),now_ns=1_000_000_001)['right_b'])
        self.assertTrue(channel.current())
        status = {**status,'mode':'project','project_session':'a'*32,'source_id':'b'*32}
        self.assertFalse(channel.current())
        with self.assertRaises(ValueError):
            channel.accept(sample,(123,0,0),now_ns=1_000_000_001)
        sample.update(status)
        with self.assertRaises(ValueError):
            channel.accept({**sample,'project_session':None},(123,0,0),now_ns=1_000_000_001)
        self.assertTrue(channel.accept(sample,(123,0,0),now_ns=1_000_000_001)['source_changed'])
        self.assertTrue(channel.current())
        self.assertTrue(channel.accept({**sample,'sequence':3},(123,0,0),now_ns=1_000_000_001)['sequence_gap'])

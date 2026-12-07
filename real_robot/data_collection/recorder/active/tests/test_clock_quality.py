import unittest
from cruzr_pico.recording.clock_quality import ClockDiscontinuity, parse_chrony, require_clock_quality, segment_quality


def evidence(offset='0.0002',source='192.168.11.2',selected='*',reach='377'):
    return f'C0A80B02,{source},4,1000,{offset},0.0001,0.0002,1,1,1,0.1,0.01,64,Normal\n^,{selected},{source},4,6,{reach},10,0.0001,0.0001,0.001\n'


class ClockQualityTests(unittest.TestCase):
    def test_selected_recent_board_clock(self):
        r=parse_chrony(evidence(),1010,expected_source='192.168.11.2')
        self.assertTrue(r['verified']);self.assertFalse(parse_chrony(evidence(),1400)['verified'])

    def test_unsynchronized_offset_and_wrong_source_rejected(self):
        for text in [evidence(offset='.1'),evidence(selected='?'),evidence(reach='0'),
                     evidence(source='192.168.11.99'),evidence().replace('Normal','Not synchronised')]:
            self.assertFalse(parse_chrony(text,1010,expected_source='192.168.11.2')['verified'])

    def test_wall_clock_step_and_stream_reordering(self):
        guard=ClockDiscontinuity()
        def item(wall,mono,host='motion'):
            return ('command','t',b'',wall,mono,{'host':host,'source_receive_wall_ns':wall,'source_receive_monotonic_ns':mono})
        guard.observe(item(10_000_000_000,1_000_000_000))
        guard.observe(item(9_999_000_000,999_000_000))  # late arrival from other reader
        self.assertEqual(guard.report()['jump_count'],0)
        guard.observe(item(11_100_000_000,2_000_000_000))
        self.assertEqual(guard.report()['jump_count'],1)
        self.assertEqual(guard.report()['events'][0]['wall_step_ns'],100_000_000)
        self.assertEqual(guard.report(1)['jump_count'],0)

    def test_negative_step_host_isolation_and_bounded_history(self):
        guard=ClockDiscontinuity(threshold_ns=100)
        for i in range(100):
            guard.observe(('t','',b'',10_000+i*1000,1000+i*2000,{'host':'vision'}))
        r=guard.report();self.assertEqual(len(r['events']),64);self.assertTrue(r['event_history_truncated'])
        self.assertLess(r['events'][-1]['wall_step_ns'],0)

    def test_clock_fault_cannot_be_erased_by_recovery_before_stop(self):
        initial={'verified':True,'failure_generation':0}
        recovered={'verified':True,'failure_generation':1}
        self.assertFalse(segment_quality(initial,recovered,{'jump_count':0})['verified'])
        self.assertFalse(segment_quality(initial,initial,{'jump_count':1})['verified'])
        self.assertFalse(segment_quality(initial,initial,{'jump_count':0},'clock_anomaly')['verified'])
        self.assertTrue(segment_quality(initial,initial,{'jump_count':0})['verified'])

    def test_source_reboot_is_not_ignored_as_stream_reordering(self):
        guard=ClockDiscontinuity()
        guard.observe(('t','',b'',200_000_000_000,100_000_000_000,{'host':'motion'}))
        guard.observe(('t','',b'',201_000_000_000,1_000_000_000,{'host':'motion'}))
        self.assertEqual(guard.report()['events'][0]['reason'],'source_monotonic_reset')

    def test_formal_export_requires_verified_clock_and_no_steps(self):
        for meta in [{},{'clock_quality':{'verified':False}}, {'clock_quality':{'verified':True,'jump_count':1}}]:
            with self.assertRaises(ValueError):require_clock_quality(meta)
            require_clock_quality(meta,allow_validation=True)
        require_clock_quality({'clock_quality':{'verified':True,'jump_count':0}})

import unittest
from cruzr_pico.recording.timing_diagnostics import summarize, unready_sources


class TimingTests(unittest.TestCase):
    def test_gap_callback_backlog_and_clock_offsets_are_distinct(self):
        rows=[{'timestamp_ns':t,'receive_monotonic_ns':t+5,
               'source_header_ns':t+50,'origin':{'dds_source_timestamp_ns':t,
               'source_receive_wall_ns':t+lag,'dds_received_timestamp_ns':0}}
              for t,lag in [(100,3),(110,4),(300,100)]]
        r=summarize({'action':rows},{'action':50},[
            {'reason':'stale_source','topics':['action']},
            {'reason':'short_contiguous_run'}])
        topic=r['topics']['action']
        self.assertEqual(topic['intervals_exceeding_age_budget'],1)
        self.assertEqual(topic['publication_to_callback']['max_ns'],100)
        self.assertEqual(topic['publication_minus_header']['min_ns'],-50)
        self.assertEqual(topic['estimated_arrival_residual']['max_ns'],5)
        self.assertEqual(r['stale_ticks_by_topic'],{'action':1})
        self.assertEqual(r['excluded_by_reason'],{'stale_source':1,'short_contiguous_run':1})

    def test_legacy_missing_metadata_does_not_become_zero_latency(self):
        r=summarize({'grip':[{'timestamp_ns':1}]},{'grip':10},[])
        self.assertEqual(r['topics']['grip']['publication_to_callback'],{'count':0})

class StartupTests(unittest.TestCase):
    def test_recent_arrival_does_not_make_old_dds_history_ready(self):
        health={'command':{'last_receive_monotonic':20.,'publication_to_callback_ns':4_000_000_000}}
        self.assertEqual(unready_sources(health,{'command':50_000_000},20.1),['command'])
        health['command']['publication_to_callback_ns']=1_000_000
        self.assertEqual(unready_sources(health,{'command':50_000_000},20.1),[])
        self.assertEqual(unready_sources(health,{'command':50_000_000},22.),['command'])

    def test_unknown_clock_and_missing_stream_are_not_ready(self):
        self.assertEqual(unready_sources({}, {'grip':100},1),['grip'])
        for lag in (None,-1):
            self.assertEqual(unready_sources({'grip':{'last_receive_monotonic':1,'publication_to_callback_ns':lag}}, {'grip':100},1),['grip'])

if __name__=='__main__': unittest.main()

import json
from pathlib import Path
import tempfile
import unittest
from cruzr_pico.recording.latency_audit import summarize_file


class LatencyAuditTests(unittest.TestCase):
    def test_outlier_and_missing_clock_cannot_be_hidden(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'timing.jsonl'
            rows=[['command',i,1,1,4,{'dds_source_timestamp_ns':1,'source_receive_wall_ns':1+v}]
                  for i,v in enumerate([100_000]*999+[209_000_000])]
            rows.append(['legacy',1,1,1,4,{}])
            path.write_text(''.join(json.dumps(r)+'\n' for r in rows))
            result=summarize_file(path);a=result['topics']['command']
            self.assertEqual(a['count'],1000)
            self.assertEqual(a['max_ns'],209_000_000)
            self.assertEqual(a['over_threshold_count']['200ms'],1)
            self.assertEqual(result['missing_timestamps'],{'legacy':1})
            self.assertEqual(result['largest_50_tail_events'][0]['publication_to_callback_ns'],209_000_000)

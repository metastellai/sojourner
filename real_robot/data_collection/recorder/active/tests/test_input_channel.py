from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src/cruzr_pico/recording'))
from input_channel import RawInputChannel


class InputChannelTests(unittest.TestCase):
    def channel(self):
        channel=object.__new__(RawInputChannel);channel.source=None;channel.sequence=0
        channel.status_reader=lambda:{'backend_pid':123,'source_id':'epoch'}
        return channel
    def packet(self):return {'schema':'cruzr_capture_raw_pico_v1','backend_pid':123,'source_id':'epoch','sequence':1,'monotonic_ns':1_000_000_000,'left':{},'right':{'b_button':True}}
    def test_actual_raw_b_and_source_restart_are_preserved(self):
        value=self.channel().accept(self.packet(),(123,0,0),now_ns=1_100_000_000)
        self.assertTrue(value['right']['b_button']);self.assertTrue(value['source_changed'])
    def test_foreign_process_and_user_rejected(self):
        for credentials in [(123,1000,1000),(124,0,0)]:
            with self.assertRaises(ValueError):self.channel().accept(self.packet(),credentials,now_ns=1_100_000_000)
    def test_stale_future_and_duplicate_do_not_toggle_recording(self):
        for now in [900_000_000,1_600_000_000]:
            with self.assertRaises(ValueError):self.channel().accept(self.packet(),(123,0,0),now_ns=now)
        c=self.channel();c.accept(self.packet(),(123,0,0),now_ns=1_100_000_000)
        with self.assertRaises(ValueError):c.accept(self.packet(),(123,0,0),now_ns=1_100_000_000)

if __name__=='__main__':unittest.main()

import unittest
from cruzr_pico.recording.relay_recovery import RelayBackoff

class ReconnectBudgetTests(unittest.TestCase):
    def test_persistent_failure_cannot_restart_at_discovery_frequency(self):
        b=RelayBackoff();attempts=0
        for second in range(600):
            if b.allowed('motion#commands',second):
                attempts+=1;b.failed('motion#commands',second)
        self.assertLessEqual(attempts,15)
        b.healthy('motion#commands')
        self.assertTrue(b.allowed('motion#commands',600))
        self.assertEqual(b.failed('motion#commands',600),2)
        self.assertTrue(b.allowed('vision#cameras',600))

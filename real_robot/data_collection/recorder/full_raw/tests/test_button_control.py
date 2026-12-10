import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src/cruzr_pico/recording'))
from button_control import BButtonToggle

class Buttons(unittest.TestCase):
    def test_startup_held_and_long_hold(self):
        b = BButtonToggle()
        self.assertFalse(b.update(True, 0))
        self.assertFalse(b.update(False, .1))
        self.assertTrue(b.update(True, .2))
        for t in (.3, .8, 1.2): self.assertFalse(b.update(True, t))
        b.update(False, 1.3)
        self.assertTrue(b.update(True, 1.4))

    def test_bounce_and_busy_press_are_not_queued(self):
        b = BButtonToggle()
        b.update(False, 0)
        self.assertTrue(b.update(True, .1))
        b.update(False, .2)
        self.assertFalse(b.update(True, .3))
        self.assertFalse(b.update(True, .8))
        b.update(False, .9, busy=True)
        self.assertFalse(b.update(True, 1., busy=True))
        self.assertFalse(b.update(True, 1.1))
        b.update(False, 1.2)
        self.assertTrue(b.update(True, 1.3))

    def test_reconnect_requires_release(self):
        b = BButtonToggle()
        b.update(False, 0)
        self.assertFalse(b.update(True, 2))
        b.update(False, 2.1)
        self.assertTrue(b.update(True, 2.2))

    def test_save_reset_ignores_stale_queued_edges(self):
        b = BButtonToggle()
        b.reset(inhibit_until=10)
        b.update(False, 9.8)
        self.assertFalse(b.update(True, 9.9))
        self.assertFalse(b.update(True, 10))
        b.update(False, 10.1)
        self.assertTrue(b.update(True, 10.2))

if __name__ == '__main__': unittest.main()

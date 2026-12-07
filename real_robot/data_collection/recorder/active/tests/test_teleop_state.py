import unittest

from teleop_state import TeleopState


class RecorderTeleopStateChecks(unittest.TestCase):
    def test_factory_uses_current_mode_without_bool_true(self):
        state = TeleopState(3)
        self.assertFalse(state.enabled('factory', 10))
        state.note_web_comm('{"content":{"main_mode":7}}', 10)
        self.assertTrue(state.enabled('factory', 12.9))
        self.assertFalse(state.enabled('project', 12.9))
        self.assertEqual(state.factory_stop_reason(13), 'factory_web_comm_stale')

    def test_zero_and_explicit_false_close_factory(self):
        state = TeleopState(3)
        state.note_web_comm('{"content":{"main_mode":7}}', 10)
        state.note_web_comm('{"content":{"main_mode":0}}', 11)
        self.assertEqual(state.factory_stop_reason(11.1), 'factory_main_mode_zero')
        state.note_web_comm('{"content":{"main_mode":7}}', 12)
        state.note_enable(False, 13)
        self.assertFalse(state.enabled('factory', 13.1))
        self.assertFalse(state.note_web_comm('{"content":{"main_mode":7}}', 12.5))

    def test_irrelevant_frames_do_not_renew_and_project_keeps_bool(self):
        state = TeleopState(3)
        state.note_enable(True, 10)
        state.note_web_comm('{"content":{"main_mode":7}}', 10)
        self.assertFalse(state.note_web_comm('{"content":{"init":true}}', 12))
        self.assertFalse(state.note_web_comm('{"content":{"main_mode":true}}', 12))
        self.assertFalse(state.enabled('factory', 13))
        self.assertTrue(state.enabled('project', 13))
        state.note_enable(False, 14)
        self.assertFalse(state.enabled('project', 14))

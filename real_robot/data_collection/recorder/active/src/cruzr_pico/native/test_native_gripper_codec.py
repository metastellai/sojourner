import unittest
from native_gripper_codec import decode_frame, encode_frame, position_command


class NativeGripCodec(unittest.TestCase):
    def test_actual_factory_recorded_field_order_roundtrip(self):
        frame = [1., 2., 3., 4., 5., .0123, .0456, 7.89, .321]
        command = decode_frame(frame)
        self.assertEqual(command, {'init':1,'mode':2,'stop':3,'reset':4,'homing':5,
                                   'pos':.0123,'vel':.0456,'force':7.89,'cur':.321})
        self.assertEqual(encode_frame(command), frame)

    def test_position_update_keeps_explicit_profile_and_uses_metres(self):
        profile = decode_frame([0,0,0,0,0,.0123,.0456,7.89,.321])
        updated = decode_frame(position_command(.025, profile))
        self.assertEqual(updated, {**profile, 'pos':.025})
        for value in [True, float('nan'), -.001, .0501]:
            with self.assertRaises(ValueError):position_command(value, profile)

    def test_init_home_mode_reset_or_missing_profile_cannot_be_replayed(self):
        profile = decode_frame([0,0,0,0,0,.0123,.0456,7.89,.321])
        for key in ['init','mode','stop','reset','homing']:
            with self.assertRaises(ValueError):position_command(.02, {**profile,key:1})
        with self.assertRaises(ValueError):position_command(.02, {})
        for bad in [[0]*8,[0]*8+[float('nan')],[.5]+[0]*8]:
            with self.assertRaises(ValueError):decode_frame(bad)


class Pgc140Profile(unittest.TestCase):
    def test_percent_speed_zero_default_and_force_endpoints(self):
        for speed in (0, .05, 100):
            for force in (0, 100):
                original=decode_frame([0,0,0,0,0,.02,speed,force,.321])
                actual=decode_frame(position_command(.03,original))
                self.assertEqual(actual,{**original,'pos':.03})

    def test_out_of_range_speed_or_force_cannot_pass_profile(self):
        original=decode_frame([0,0,0,0,0,.02,0,50,.321])
        for key in ('vel','force'):
            for value in (-.01,100.01):
                with self.assertRaises(ValueError):
                    position_command(.03,{**original,key:value})

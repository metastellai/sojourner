import unittest
from cruzr_pico.training_profile import ACTION_ANCHOR_TOPIC, CAMERAS, align_streams, align_segments, capture_contract


class TrainingProfileTests(unittest.TestCase):
    def streams(self):
        return {name:[1_000_000_000+round(i*1e9/c['source_hz']) for i in range(c['source_hz']*2)]
                for name,c in CAMERAS.items()}

    def test_30_30_12_becomes_common_10_without_future_images(self):
        streams = self.streams()
        rows = align_streams(streams, {k:v['max_age_ns'] for k,v in CAMERAS.items()})
        self.assertEqual(len(rows),20)
        self.assertTrue(all(b['timestamp_ns']-a['timestamp_ns']==100_000_000 for a,b in zip(rows,rows[1:])))
        for row in rows:
            for camera,index in row['indices'].items():
                self.assertLessEqual(streams[camera][index],row['timestamp_ns'])
        self.assertEqual([len(t) for t in streams.values()],[60,60,24])

    def test_interior_head_gap_is_not_hidden_by_compacting_time(self):
        streams=self.streams();streams['head']=[t for t in streams['head'] if not 1_400_000_000<t<1_900_000_000]
        with self.assertRaisesRegex(ValueError,'Interior data gap'):
            align_streams(streams,{k:v['max_age_ns'] for k,v in CAMERAS.items()})

    def test_missing_and_duplicate_timestamps_rejected(self):
        for replacement in ([],[1,1],[2,1]):
            streams=self.streams();streams['head']=replacement
            with self.assertRaises(ValueError):
                align_streams(streams,{k:v['max_age_ns'] for k,v in CAMERAS.items()})

    def test_gap_splits_episodes_without_shortening_source_time(self):
        streams=self.streams();streams['head']=[t for t in streams['head'] if not 1_400_000_000<t<1_900_000_000]
        plan=align_segments(streams,{k:v['max_age_ns'] for k,v in CAMERAS.items()},minimum_frames=2)
        self.assertEqual(len(plan['segments']),2)
        self.assertTrue(plan['excluded'])
        for segment in plan['segments']:
            self.assertTrue(all(b['timestamp_ns']-a['timestamp_ns']==100_000_000 for a,b in zip(segment,segment[1:])))
        self.assertGreater(plan['segments'][1][0]['timestamp_ns']-plan['segments'][0][-1]['timestamp_ns'],100_000_000)

    def test_contract_has_native_vectors_and_separate_raw_rates(self):
        profile=capture_contract()
        self.assertEqual(profile['raw']['camera_max_hz'],0)
        self.assertEqual(profile['training']['fps'],10)
        self.assertEqual(len(profile['training']['state_names']),24)
        self.assertEqual(len(profile['training']['action_names']),24)
        self.assertEqual(profile['training']['state_names'],profile['training']['action_names'])
        self.assertEqual(profile['training']['state_units'],profile['training']['action_units'])
        self.assertEqual(profile['schema'],'cruzr_capture_training_v5_matched_vectors')
        self.assertEqual(profile['training']['action_units'],['rad']*20+['m']*2+['rad/s']*2)
        self.assertEqual(profile['controller'],'manipulation_controller')
        self.assertEqual(profile['training']['timeline_anchor'],ACTION_ANCHOR_TOPIC)
        self.assertIn('cmd_vel',profile['training']['base_action_source'])
        self.assertEqual(profile['training']['excluded_action_groups'],[])

    def test_sensor_start_does_not_move_action_grid(self):
        anchor=[1_013_000_000+i*4_000_000 for i in range(500)]
        for camera_start in (1_041_000_000,1_079_000_000):
            streams={'action':anchor,'camera':[camera_start+i*30_000_000 for i in range(65)]}
            plan=align_segments(streams,{'action':50_000_000,'camera':100_000_000},action_anchor='action')
            self.assertEqual(plan['timeline_origin_ns'],anchor[0])
            for row in plan['segments'][0]:
                self.assertEqual((row['timestamp_ns']-anchor[0])%100_000_000,0)
                self.assertEqual(row['action_timestamp_ns'],anchor[row['indices']['action']])

    def test_observation_aligns_to_actual_action_not_later_nominal_tick(self):
        streams={'action':[1_000_000_000+i*7_000_000 for i in range(300)],
                 'camera':[1_000_000_000+i*1_000_000 for i in range(2100)]}
        rows=align_streams(streams,{'action':50_000_000,'camera':100_000_000},action_anchor='action')
        row=rows[1]
        self.assertEqual(row['timestamp_ns'],1_100_000_000)
        self.assertEqual(row['action_timestamp_ns'],1_098_000_000)
        self.assertEqual(streams['camera'][row['indices']['camera']],row['action_timestamp_ns'])
        self.assertEqual(row['action_tick_lag_ns'],2_000_000)

    def test_fresh_sensors_cannot_bridge_an_action_gap(self):
        times=[1_000_000_000+i*10_000_000 for i in range(200)]
        streams={'action':[t for t in times if not 1_200_000_000<t<1_700_000_000],'camera':times}
        plan=align_segments(streams,{'action':50_000_000,'camera':100_000_000},minimum_frames=2,action_anchor='action')
        self.assertEqual(len(plan['segments']),2)
        self.assertTrue(any('action' in row.get('topics',[]) for row in plan['excluded']))

    def test_missing_action_anchor_does_not_fall_back_to_sensor_time(self):
        with self.assertRaisesRegex(ValueError,'Missing action timeline anchor'):
            align_segments({'camera':[1,2]}, {'camera':100}, action_anchor='action')


if __name__=='__main__':unittest.main()

import copy
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src/cruzr_pico/native'))
sys.path.insert(0,str(ROOT/'src/cruzr_pico/recording'))
from fullbody import GROUPS, tracks_from_events, prepare, preparation_path, prepare_start, validate, digest
from capture_profile import camera_selected, verify_live_pico


class FullbodyTests(unittest.TestCase):
    def fixture(self):
        events={}
        for i,(group,names) in enumerate(GROUPS.items()):
            rows=[]
            for j in range(20):
                q={n:0. for n in names}
                if group.endswith('_grip'): q[names[0]]=.02
                elif group=='right_arm': q[names[0]]=j*.001
                r={'timestamp_ns':1_000_000_000+i*100_000+j*10_000_000,'positions':q}
                if group.endswith('_grip'):
                    r['profile']={'init':0,'mode':0,'stop':0,'reset':0,'homing':0,'pos':.02,'vel':.05,'force':10.,'cur':.2}
                rows.append(r)
            events[group]=rows
        return events

    def source(self,events):
        s=tracks_from_events(events);s['sha256']=digest(s);return s

    def contract(self):return json.loads((ROOT/'src/cruzr_pico/native/fullbody_contract.json').read_text())

    def test_independent_tracks_do_not_invent_cross_arm_velocity(self):
        p=prepare(self.source(self.fixture()),self.contract(),speed=.5)
        self.assertEqual(set(p['tracks']),set(GROUPS))
        self.assertAlmostEqual(p['statistics']['right_arm']['max_velocity']['R_shoulder_pitch_joint'],.05)
        self.assertFalse(p['live_accepted'])
        self.assertEqual(p['loop_num'],1)
        self.assertEqual(validate(p,self.contract()),p)

    def test_prepare_start_is_separate_and_requires_idle(self):
        p=prepare(self.source(self.fixture()),self.contract())
        q=dict(p['initial_command']);q['head_pitch_joint']=.01
        snap={'model_sha256':p['model_sha256'],'ready':True,'gripper_ready':True,'active_goal_ids':[],
              'reference_source':'published native command; never encoder reseeding',
              'q_command':{k:v for k,v in q.items() if not k.endswith('gripper')},
              'q_gripper_command':{k:v for k,v in q.items() if k.endswith('gripper')},
              'gripper_commands':{n:{'init':0,'mode':0,'stop':0,'reset':0,'homing':0,'pos':.02,'vel':.05,'force':10.,'cur':.2}
                                  for n in ('left_gripper','right_gripper')}}
        transition=prepare_start(p,snap,self.contract())
        self.assertEqual(transition['final_command'],p['initial_command'])
        self.assertFalse(transition['collision_path_verified'])
        snap['active_goal_ids']=['other-task']
        with self.assertRaises(ValueError):prepare_start(p,snap,self.contract())

    def test_missing_group_and_gap_rejected(self):
        events=self.fixture();events['head']=[]
        with self.assertRaises(ValueError): prepare(self.source(events),self.contract())
        events=self.fixture();events['right_arm']=events['right_arm'][:2]+events['right_arm'][15:]
        with self.assertRaises(ValueError): prepare(self.source(events),self.contract())

    def test_conflicting_timestamp_rejected(self):
        e=self.fixture();r=copy.deepcopy(e['head'][0]);r['positions']['head_pitch_joint']=.1;e['head'].append(r)
        with self.assertRaises(ValueError):self.source(e)

    def test_profile_reset_rejected(self):
        e=self.fixture();e['right_grip'][0]['profile']['reset']=1
        with self.assertRaises(ValueError):self.source(e)

    def test_speed_and_digest_rejected(self):
        s=self.source(self.fixture())
        with self.assertRaises(ValueError):prepare(s,self.contract(),speed=2)
        s['tracks']['head'][0]['positions']['head_pitch_joint']=.1
        with self.assertRaises(ValueError):prepare(s,self.contract())

    def test_preparation_bounded_velocity_and_endpoints(self):
        path=preparation_path({'j':0.},{'j':1.},{'j':{'lower':-2.,'upper':2.,'velocity':.4}})
        self.assertEqual(path[0]['positions']['j'],0.)
        self.assertEqual(path[-1]['positions']['j'],1.)
        self.assertLessEqual(max(abs(b['positions']['j']-a['positions']['j'])/(b['t']-a['t']) for a,b in zip(path,path[1:])),.2+1e-8)
        with self.assertRaises(ValueError):preparation_path({'j':0.},{'j':1.},{'j':{'lower':-2.,'upper':2.,'velocity':0}})

    def test_three_rgbd_selection(self):
        self.assertTrue(camera_selected('/sensor/camera/wrist_right/depth/raw','three-rgbd'))
        self.assertFalse(camera_selected('/sensor/camera/chassis_front_rgbd/color/raw','three-rgbd'))
        self.assertFalse(camera_selected('/sensor/camera/stereo/depth/raw','three-color'))

    def test_mapper_files_can_be_verified_without_running_the_app(self):
        mapper_sha = '73a0c6e45ebf5eb45e166d2d2d34696de7bb6b41065022842433a2d66d78ebf6'
        config_sha = 'bb34f54b94c229fb82832cd4ec0c20bb2d469affaf68197f276c6d090c32a0fa'
        reply = SimpleNamespace(returncode=0, stdout=f'{mapper_sha}  -\n{config_sha}  -\n')
        with patch('subprocess.run', return_value=reply) as run, patch(
                'input_channel.guard_status', return_value={'source_id': 'test'}):
            profile = verify_live_pico()
            self.assertTrue(profile['mapper_verified'])
            self.assertFalse(profile['runtime_mode_verified'])
            command = run.call_args.args[0][-1]
            self.assertIn('pipefail', command)
            self.assertIn('docker cp -L', command)
            self.assertNotIn('docker exec', command)
            reply.stdout = reply.stdout.replace(config_sha, '0' * 64)
            with self.assertRaisesRegex(RuntimeError, 'YAML differs'):
                verify_live_pico()
            reply.returncode = 1
            with self.assertRaisesRegex(RuntimeError, 'could not be read'):
                verify_live_pico()

if __name__=='__main__':unittest.main()

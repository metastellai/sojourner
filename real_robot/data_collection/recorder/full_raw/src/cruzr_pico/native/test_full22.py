import json
from copy import deepcopy
from pathlib import Path
import unittest
from adapter import prepare
from native_full22 import NAMES, UNITS, GRIPPERS
from native_gripper_codec import decode_frame
from trajectory import ARMS, BODY, MODEL, validate_plan


class Full22Preparation(unittest.TestCase):
    def setUp(self):
        self.contract = json.loads(Path(__file__).with_name('motion_contract.json').read_text())
        self.q = {**{n:0. for n in ARMS}, **self.contract['body_reference']}
        self.snapshot = {'model_sha256':MODEL,'ready':True,
            'reference_source':'published native command; never encoder reseeding',
            'gripper_ready':True,'gripper_reference_source':'published native GripCmd; never measured state',
            'q_command':self.q,'q_gripper_command':{n:.02 for n in GRIPPERS},
            'gripper_commands':{n:decode_frame([0,0,0,0,0,.02,.05,1.,.2]) for n in GRIPPERS},
            'active_goal_ids':['existing-native-task']}
        self.target={**self.q, **{n:.021 for n in GRIPPERS}}
        self.request={'model_sha256':MODEL,'checkpoint_id':'synthetic22','observation_id':'frame-1',
            'action_schema':{'names':list(NAMES),'units':UNITS,'encoding':'absolute_joint_positions',
                             'normalized':False,'period_s':.2},
            'actions':[[self.target[n] for n in NAMES]]}

    def test_named22_generates_native_nine_field_grip_frames_and_holds_body(self):
        plan=prepare('pi05',self.request,self.snapshot,self.contract)
        self.assertEqual(plan['arguments']['robot'],'utars_with_grip')
        self.assertEqual(plan['motion_data']['left_grip'][-1]['q'],[0,0,0,0,0,.021,.05,1.,.2])
        self.assertFalse(plan['body_commands_included'])
        self.assertFalse(plan['live_gripper_execution_accepted'])
        self.assertEqual(plan['source']['full22_input'],self.request)
        self.assertEqual(plan['source']['preparation_active_goal_ids'],['existing-native-task'])
        self.assertEqual(validate_plan(plan,self.contract),plan)

    def test_mixed_units_body_motion_and_profile_reset_cannot_be_hidden(self):
        bad=deepcopy(self.request);bad['action_schema']['units']='rad'
        with self.assertRaises(ValueError):prepare('pi05',bad,self.snapshot,self.contract)
        bad=deepcopy(self.request);bad['actions'][0][list(NAMES).index(BODY[0])]+=.01
        with self.assertRaises(ValueError):prepare('pi05',bad,self.snapshot,self.contract)
        bad=deepcopy(self.snapshot);bad['gripper_commands']['left_gripper']['homing']=1
        with self.assertRaises(ValueError):prepare('pi05',self.request,bad,self.contract)

    def test_no_grip_reference_no_substitution_of_measured_position(self):
        snapshot=deepcopy(self.snapshot);snapshot['gripper_ready']=False
        snapshot['gripper_feedback']={n:{'pos':.02} for n in GRIPPERS}
        with self.assertRaises(ValueError):prepare('pi05',self.request,snapshot,self.contract)

    def test_original_timestamped22_replay_and_first_grip_continuity(self):
        start={**self.q, **self.snapshot['q_gripper_command']}
        rows=[{'model_sha256':MODEL,'units':UNITS,'positions':r,'timestamp_ns':1_000_000_000+i*200_000_000}
              for i,r in enumerate([start,self.target])]
        plan=prepare('replay',rows,self.snapshot,self.contract)
        self.assertEqual(plan['times_s'],[0.,.2]);validate_plan(plan,self.contract)
        rows[0]['positions']={**start,'left_gripper':.025}
        with self.assertRaises(ValueError):prepare('replay',rows,self.snapshot,self.contract)

    def test_tampering_grip_frame_native_robot_or_source_is_rejected(self):
        plan=prepare('pi05',self.request,self.snapshot,self.contract)
        for key in ['frame','robot','body']:
            bad=deepcopy(plan)
            if key=='frame':bad['motion_data']['left_grip'][-1]['q'][5]=.03
            elif key=='robot':bad['arguments']['robot']='utars'
            else:bad['body_hold_policy']='ignore body channels'
            with self.assertRaises(ValueError):validate_plan(bad,self.contract)

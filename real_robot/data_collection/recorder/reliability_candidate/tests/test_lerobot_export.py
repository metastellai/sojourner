"""Serialized CDR + 30/30/12 Hz -> official LeRobot writer/reader round trip.

Run with the isolated dataset interpreter. No ROS graph or hardware involved.
"""
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import numpy as np
from rosbags.typesys import Stores, get_typestore, get_types_from_msg
from contextlib import ExitStack
from cruzr_pico.lerobot_export import COMMANDS, GRIP_CMD, GRIP_STATE, JOINT_STATE, Source, export_episode
from cruzr_pico.training_profile import ACTION_ANCHOR_TOPIC, ACTION_JOINTS, CAMERAS, MODEL_SHA256, STATE_JOINTS, VECTOR_NAMES
from cruzr_pico.base_data import ACTUATORS, ODOMETRY, IMUS, FORCES, WHEELS

DEFS = {
    'mc_task_msgs/msg/JointCmd':'string name\nint32 control_mode\nfloat64 position\n',
    'mc_task_msgs/msg/RobotCommand':'std_msgs/Header header\nmc_task_msgs/JointCmd[] joint_cmd\n',
    'ecat_task_msgs/msg/GripStatus':'std_msgs/Header header\nfloat64 pos\n',
    'ecat_task_msgs/msg/GripCmd':'std_msgs/Header header\nint32 init\nint32 mode\nint32 stop\nint32 reset\nint32 homing\nfloat64 pos\n',
    'mc_state_msgs/msg/ActuatorInfo':'string name\nstring type\nint32 control_mode\nint32 error_code\nfloat64 cmd_vel\nfloat64 velocity\n',
    'mc_state_msgs/msg/ActuatorState':'std_msgs/Header header\nmc_state_msgs/ActuatorInfo[] act_item\n',
}


def fixture(root):
    store=get_typestore(Stores.ROS2_HUMBLE)
    definitions={}
    for name, definition in DEFS.items():
        definitions.update(get_types_from_msg(definition,name))
        package,_,short=name.split('/')
        path=root/'interfaces'/package/'msg'/(short+'.msg');path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(definition)
    store.register(definitions)
    types=store.types
    def header(t):
        return types['std_msgs/msg/Header'](types['builtin_interfaces/msg/Time'](t//10**9,t%10**9),'test_frame')
    (root/'raw').mkdir()
    with sqlite3.connect(root/'raw/raw_0.db3') as db, (root/'receive_timing.jsonl').open('w') as timing:
        db.executescript('CREATE TABLE topics(id INTEGER,name TEXT,type TEXT); CREATE TABLE messages(id INTEGER PRIMARY KEY,topic_id INTEGER,timestamp INTEGER,data BLOB);')
        all_topics=[JOINT_STATE,ACTUATORS,ODOMETRY,*IMUS,*FORCES,*COMMANDS,*GRIP_STATE,*GRIP_CMD,*[c['topic'] for c in CAMERAS.values()]]
        camera_topics={v['topic']:v for v in CAMERAS.values()}
        for tid,topic in enumerate(all_topics):
            hz=camera_topics[topic]['source_hz'] if topic in camera_topics else 100
            if topic in camera_topics: typ='sensor_msgs/msg/Image'
            elif topic==JOINT_STATE: typ='sensor_msgs/msg/JointState'
            elif topic in COMMANDS: typ='mc_task_msgs/msg/RobotCommand'
            elif topic in GRIP_CMD: typ='ecat_task_msgs/msg/GripCmd'
            elif topic==ACTUATORS:typ='mc_state_msgs/msg/ActuatorState'
            elif topic==ODOMETRY:typ='nav_msgs/msg/Odometry'
            elif topic in IMUS:typ='sensor_msgs/msg/Imu'
            elif topic in FORCES:typ='geometry_msgs/msg/WrenchStamped'
            else: typ='ecat_task_msgs/msg/GripStatus'
            db.execute('INSERT INTO topics VALUES (?,?,?)',(tid,topic,typ))
            for i in range(hz*2):
                t=1_000_000_000+round(i*1e9/hz)
                if topic in camera_topics:
                    msg=types[typ](header(t),24,32,'rgb8',0,96,np.full(24*32*3,i%200,dtype=np.uint8))
                elif topic==JOINT_STATE:
                    q=np.arange(22,dtype=np.float64)/100
                    msg=types[typ](header(t),list(STATE_JOINTS),q,q*0,q*0)
                elif topic in COMMANDS:
                    msg=types[typ](header(t),[types['mc_task_msgs/msg/JointCmd'](name,2,.1) for name in COMMANDS[topic]])
                elif topic==ACTUATORS:
                    msg=types[typ](header(t),[types['mc_state_msgs/msg/ActuatorInfo'](a,'cruzr_s2_wheel',1,0,v,9.)
                        for (_,a,_),v in zip(WHEELS,[1.2,-.4])])
                elif topic==ODOMETRY:
                    pose=types['geometry_msgs/msg/Pose'](types['geometry_msgs/msg/Point'](1.,2.,0.),types['geometry_msgs/msg/Quaternion'](0.,0.,0.,1.))
                    twist=types['geometry_msgs/msg/Twist'](types['geometry_msgs/msg/Vector3'](.5,0.,0.),types['geometry_msgs/msg/Vector3'](0.,0.,.2))
                    msg=types[typ](header(t),'base_link',types['geometry_msgs/msg/PoseWithCovariance'](pose,np.zeros(36)),
                        types['geometry_msgs/msg/TwistWithCovariance'](twist,np.zeros(36)))
                elif topic in IMUS:
                    q=types['geometry_msgs/msg/Quaternion'](0.,0.,0.,1.);v=types['geometry_msgs/msg/Vector3'](0.,0.,0.)
                    msg=types[typ](header(t),q,np.zeros(9),v,np.zeros(9),v,np.zeros(9))
                elif topic in FORCES:
                    v=types['geometry_msgs/msg/Vector3'](1.,2.,3.)
                    msg=types[typ](header(t),types['geometry_msgs/msg/Wrench'](v,v))
                elif topic in GRIP_CMD: msg=types[typ](header(t),0,0,0,0,0,.02)
                else: msg=types[typ](header(t),.01)
                raw=store.serialize_cdr(msg,typ)
                wall=t+1_700_000_000_000_000_000
                db.execute('INSERT INTO messages(topic_id,timestamp,data) VALUES (?,?,?)',(tid,wall,raw))
                timing.write(json.dumps([topic,i+1,wall,t,len(raw),{'host':'isolated_fixture','source_sequence':i+1}])+'\n')
    (root/'session.json').write_text(json.dumps({'schema':'cruzr_teleop_blackbox_v1','phase':'finished',
        'identity':{'model':{'sha256':MODEL_SHA256}},'camera_max_hz':0,'validation_only':True,
        'task':'isolated capture format acceptance','writer_error':None,
        'base_source_profile':{'schema':'cruzr_native_base_data_v1','joint_control_mode':'velocity',
            'wheels':[dict(joint=j,actuator=a,reduction=r) for j,a,r in WHEELS],
            'controller':{'type':'chassis_controllers::TwoWheelDiff','state':'running',
                'claimed_resources':[{'resources':[j for j,_,_ in WHEELS]}]}}}))


class ExportTests(unittest.TestCase):
    def test_clock_alignment_preserves_headers_and_removes_receive_jitter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);fixture(root)
            records=[json.loads(line) for line in (root/'receive_timing.jsonl').read_text().splitlines()]
            with sqlite3.connect(root/'raw/raw_0.db3') as db:
                for row in records:
                    # Deliberately reorder transport arrivals, keeping native sequence/header.
                    jitter=(row[1]%5)*10_000_019
                    tid,=db.execute('SELECT id FROM topics WHERE name=?',(row[0],)).fetchone()
                    db.execute('UPDATE messages SET timestamp=? WHERE topic_id=? AND timestamp=?',(row[2]+jitter,tid,row[2]))
                    row[2]+=jitter;row[3]+=jitter
            (root/'receive_timing.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in records))
            with ExitStack() as stack:
                source=Source(root,stack);report=source.normalize_clocks()
                self.assertFalse(report['source_headers_mutated'])
                for rows in source.streams.values():
                    self.assertTrue(all(b['timestamp_ns']>a['timestamp_ns'] for a,b in zip(rows,rows[1:])))
                    self.assertTrue(all(r['source_header_ns']+report['host_offsets_ns']['isolated_fixture']==r['timestamp_ns'] for r in rows))

    def test_mixed_rate_cdr_round_trip_keeps_raw_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'episode';root.mkdir();fixture(root)
            bag=root/'raw/raw_0.db3';before=hashlib.sha256(bag.read_bytes()).hexdigest()
            out=root/'derived/training_10hz'
            with self.assertRaisesRegex(ValueError,'Validation capture'):
                export_episode(root,out)
            result=export_episode(root,out,allow_validation=True)
            self.assertEqual(result['frames'],20)
            self.assertFalse(result['training_ready'])
            self.assertTrue(result['verified_official_reader'])
            from lerobot.datasets.lerobot_dataset import LeRobotDataset
            dataset=LeRobotDataset('local/cruzr_s2',root=out/'lerobot_v3',video_backend='pyav')
            self.assertEqual(tuple(dataset[0]['action'].shape),(24,))
            np.testing.assert_allclose(dataset[0]['action'][-2:].numpy(),[1.2,.4])
            # Measured positions are reordered by name, with measured wheel
            # velocities replacing wheel angles only in the policy state.
            q=dict(zip(STATE_JOINTS,np.arange(22)/100))
            expected_state=[q[n] for n in ACTION_JOINTS]+[.01,.01,9.,-9.]
            np.testing.assert_allclose(dataset[0]['observation.state'].numpy(),expected_state)
            np.testing.assert_allclose(dataset[0]['observation.joint_position'].numpy(),np.arange(22)/100)
            info=json.loads((out/'lerobot_v3/meta/info.json').read_text())
            self.assertEqual(info['features']['observation.state']['names'],list(VECTOR_NAMES))
            self.assertEqual(info['features']['action']['names'],list(VECTOR_NAMES))
            self.assertEqual(result['contract']['training']['state_units'],result['contract']['training']['action_units'])
            self.assertNotEqual(dataset[0]['action'][-1].item(),9.)
            self.assertEqual(tuple(dataset[0]['observation.base_pose'].shape),(7,))
            self.assertEqual(tuple(dataset[0]['observation.base_twist'].shape),(6,))
            self.assertEqual(hashlib.sha256(bag.read_bytes()).hexdigest(),before)
            self.assertEqual(json.loads((out/'lerobot_v3/meta/info.json').read_text())['fps'],10)
            rows=[json.loads(l) for l in (out/'alignment.jsonl').read_text().splitlines()]
            self.assertEqual(len(rows),20)
            for row in rows:
                self.assertTrue(all(s['age_ns']>=0 for s in row['sources'].values()))
                self.assertEqual(row['action_anchor_topic'],ACTION_ANCHOR_TOPIC)
                self.assertEqual(row['action_reference_normalized_ns'],row['sources'][ACTION_ANCHOR_TOPIC]['timestamp_ns'])
                self.assertTrue(all(s['timestamp_ns']<=row['action_reference_normalized_ns'] for s in row['sources'].values()))
            self.assertEqual(result['action_timeline']['anchor_topic'],ACTION_ANCHOR_TOPIC)
            with self.assertRaises(FileExistsError):export_episode(root,out,allow_validation=True)


if __name__=='__main__':unittest.main()

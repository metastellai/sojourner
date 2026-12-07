import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from cruzr_pico.dataset import check_episode, ARMS, CAMERAS

class Quality(unittest.TestCase):
    def make(self, directory, sdk=False):
        (directory/'raw').mkdir()
        with sqlite3.connect(directory/'raw/raw_0.db3') as c:
            c.executescript('CREATE TABLE topics(id INTEGER,name TEXT); CREATE TABLE messages(id INTEGER,topic_id INTEGER);')
            for i, topic in enumerate(ARMS+CAMERAS+['/mc/whole_joint_states']+(['/mc/sdk/robot_command'] if sdk else [])):
                c.execute('INSERT INTO topics VALUES (?,?)',(i,topic))
                c.execute('INSERT INTO messages VALUES (?,?)',(i,i))
        (directory/'session.json').write_text(json.dumps({'phase':'finished','demonstration_complete':True,
            'native_relays':[{'host':'vision','finished':{'queue_drops':{CAMERAS[0]:12},'queued_at_shutdown':1}}]}))

    def test_remote_drops_not_hidden_by_empty_local_counter(self):
        with tempfile.TemporaryDirectory() as d:
            self.make(Path(d));r=check_episode(d)
            self.assertTrue(r['arm_export_candidate'])
            self.assertTrue(any('drops' in w for w in r['warnings']))
            self.assertFalse(r['training_ready']);self.assertFalse(r['replay_accepted'])

    def test_sdk_source_blocks_native_label(self):
        with tempfile.TemporaryDirectory() as d:
            self.make(Path(d),sdk=True);r=check_episode(d)
            self.assertFalse(r['arm_export_candidate'])
            self.assertTrue(any('SDK' in b for b in r['blockers']))

if __name__ == '__main__': unittest.main()

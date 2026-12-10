"""Read-only episode checks. No interpolation, playback or robot communication."""
import json
import sqlite3
from pathlib import Path
from .base_data import ACTUATORS, ODOMETRY, IMUS, FORCES, validate_profile

ARMS = ['/mc/left_arm/joint_command', '/mc/right_arm/joint_command']
CAMERAS = [f'/sensor/camera/{c}/color/raw' for c in ('stereo', 'wrist_left', 'wrist_right')]
FULLBODY = [f'/mc/{g}/joint_command' for g in ('head','waist','lifter')]+[f'/ecat/{s}_grip/cmd' for s in ('left','right')]

def check_episode(directory):
    directory = Path(directory)
    meta = json.loads((directory/'session.json').read_text())
    blockers, warnings = [], []
    if meta.get('phase') != 'finished' or meta.get('writer_error'):
        blockers.append('Recording has not finished successfully')
    if not meta.get('demonstration_complete', False):
        warnings.append('No confirmed manual B-stop; inspect session boundaries')
    counts = {}
    integrity = []
    for db in sorted([*(directory/'raw').glob('*.db3'), *(directory/'camera_raw').glob('*.db3')]):
        with sqlite3.connect(db.resolve().as_uri()+'?mode=ro', uri=True) as c:
            result = c.execute('PRAGMA quick_check').fetchall()
            integrity.append({'file': db.name, 'ok': result == [('ok',)]})
            for name, count in c.execute('SELECT t.name,COUNT(m.id) FROM topics t LEFT JOIN messages m ON m.topic_id=t.id GROUP BY t.id'):
                counts[name] = counts.get(name, 0)+count
    if not integrity or not all(v['ok'] for v in integrity): blockers.append('Missing or corrupt SQLite bag')
    for topic in ARMS+['/mc/whole_joint_states']:
        if not counts.get(topic): blockers.append('Missing '+topic)
    if counts.get('/mc/sdk/robot_command'):
        blockers.append('SDK commands present; native execution source is ambiguous')
    missing_cameras = [t for t in CAMERAS if not counts.get(t)]
    if meta.get('camera_profile') == 'three-rgbd':
        missing_cameras += [t.replace('/color/', '/depth/') for t in CAMERAS if not counts.get(t.replace('/color/', '/depth/'))]
    if missing_cameras: warnings.append('Missing camera streams: '+', '.join(missing_cameras))
    drops = {'local': meta.get('queue_dropped_messages', {})}
    for i, relay in enumerate(meta.get('native_relays', [])):
        drops[f"{relay.get('host')}#{i}"] = relay.get('finished', relay.get('stats', {})).get('queue_drops', {})
        if relay.get('errors') or relay.get('returncode') not in (None, 0):
            warnings.append('Native relay errors: '+str(relay.get('host')))
        if relay.get('finished', {}).get('queued_at_shutdown', 0):
            warnings.append('Native relay had undrained messages: '+str(relay.get('host')))
    if any(any(v for v in d.values()) for d in drops.values()): warnings.append('Observed capture queue drops; not lossless')
    fullbody_missing = [t for t in FULLBODY if not counts.get(t)]
    base_missing=[t for t in (ACTUATORS,ODOMETRY,*IMUS,*FORCES) if not counts.get(t)]
    fullbody_blockers=['Missing '+t for t in base_missing]
    try:validate_profile(meta.get('base_source_profile',{}))
    except ValueError as error:fullbody_blockers.append(str(error))
    return {'session': str(directory), 'phase': meta.get('phase'), 'blockers': blockers,
            'warnings': warnings, 'topic_counts': counts, 'queue_drops': drops,
            'sqlite_integrity': integrity, 'arm_export_candidate': not blockers,
            'fullbody_missing': fullbody_missing, 'missing_cameras': missing_cameras,
            'upper_body_export_candidate': not blockers and not fullbody_missing,
            'fullbody_export_candidate': not blockers and not fullbody_missing and not fullbody_blockers,
            'fullbody_blockers': fullbody_blockers,
            'replay_accepted': False, 'training_ready': False,
            'next_check': 'Original command timestamp gaps, limits, start continuity and hardware acceptance still required'}

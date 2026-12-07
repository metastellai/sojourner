"""Whole-body source tracks and explicit preparation. No ROS publishers or goals.

Keep a common source clock, but retain each component's own timestamps. Never
measure velocity on a causal merge of asynchronous left/right samples.
"""
import bisect
import hashlib
import json
import math
import sqlite3
from pathlib import Path
from trajectory import MODEL, ARMS, BODY, finite
from native_gripper_codec import FIELDS, position_command

GROUPS = {'left_arm': ARMS[:7], 'right_arm': ARMS[7:], 'head': BODY[:2],
          'waist': BODY[2:3], 'lifter': BODY[3:],
          'left_grip': ('left_gripper',), 'right_grip': ('right_gripper',)}
TOPICS = {('/ecat/'+g+'/cmd' if g.endswith('_grip') else '/mc/'+g+'/joint_command'): g for g in GROUPS}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def tracks_from_events(events, *, max_gap_s=.05):
    tracks, issues = {}, []
    for group, names in GROUPS.items():
        unique = {}
        for row in events.get(group, []):
            stamp = row['timestamp_ns']
            if isinstance(stamp, bool) or not isinstance(stamp, int) or stamp <= 0:
                raise ValueError('Missing integer source timestamp: '+group)
            if set(row['positions']) != set(names): raise ValueError('Incomplete component: '+group)
            row = {**row, 'positions': {n: finite(row['positions'][n]) for n in names}}
            if group.endswith('_grip'):
                position_command(row['positions'][names[0]], row['profile'])
            if stamp in unique and unique[stamp] != row: raise ValueError('Conflicting source timestamp: '+group)
            unique[stamp] = row
        rows = sorted(unique.values(), key=lambda r: r['timestamp_ns'])
        if len(rows) < 2: issues.append('缺少足够的全身控制目标：'+group)
        else:
            gap = max((b['timestamp_ns']-a['timestamp_ns'])/1e9 for a,b in zip(rows,rows[1:]))
            if gap > max_gap_s: issues.append(f'{group} 控制目标间断 {gap:.3f} 秒')
        tracks[group] = rows
    starts = [r[0]['timestamp_ns'] for r in tracks.values() if r]
    ends = [r[-1]['timestamp_ns'] for r in tracks.values() if r]
    overlap = [max(starts), min(ends)] if starts and ends else None
    if overlap and overlap[1] <= overlap[0]: issues.append('全身控制目标没有共同时间区间')
    return {'schema': 'cruzr_fullbody_source_v1', 'model_sha256': MODEL, 'tracks': tracks,
            'common_interval_ns': overlap, 'issues': issues,
            'clock': 'source headers from PC1; receiver clocks are not used as motion time',
            'max_gap_s': max_gap_s}


def export_episode(directory, *, from_s=0., to_s=None):
    from rclpy.serialization import deserialize_message
    from mc_task_msgs.msg import RobotCommand
    from ecat_task_msgs.msg import GripCmd
    directory = Path(directory)
    meta = json.loads((directory/'session.json').read_text())
    if meta.get('phase') != 'finished' or meta.get('writer_error'): raise ValueError('录制尚未成功结束')
    if meta.get('identity', {}).get('model', {}).get('sha256') != MODEL: raise ValueError('机器人模型标识不匹配')
    events = {g: [] for g in GROUPS}
    for file in sorted((directory/'raw').glob('*.db3')):
        with sqlite3.connect(file.resolve().as_uri()+'?mode=ro', uri=True) as db:
            for tid, topic, typ in db.execute('SELECT id,name,type FROM topics'):
                if topic == '/mc/sdk/robot_command' and db.execute('SELECT 1 FROM messages WHERE topic_id=? LIMIT 1',(tid,)).fetchone():
                    raise ValueError('数据中有 SDK 指令，执行来源不明确')
                if topic not in TOPICS: continue
                group = TOPICS[topic]; grip = group.endswith('_grip')
                expected = 'ecat_task_msgs/msg/GripCmd' if grip else 'mc_task_msgs/msg/RobotCommand'
                if typ != expected: raise ValueError('消息类型不匹配：'+topic)
                for (raw,) in db.execute('SELECT data FROM messages WHERE topic_id=? ORDER BY timestamp',(tid,)):
                    msg = deserialize_message(raw, GripCmd if grip else RobotCommand)
                    row = {'timestamp_ns': int(msg.header.stamp.sec)*10**9+int(msg.header.stamp.nanosec)}
                    if grip:
                        row.update(positions={GROUPS[group][0]: msg.pos}, profile={k:getattr(msg,k) for k in FIELDS})
                    else:
                        if any(j.control_mode != 2 for j in msg.joint_cmd): raise ValueError('非位置控制目标：'+group)
                        if len({j.name for j in msg.joint_cmd}) != len(msg.joint_cmd): raise ValueError('重复关节名称')
                        row['positions'] = {j.name: j.position for j in msg.joint_cmd}
                    events[group].append(row)
    result = tracks_from_events(events)
    result['session'] = directory.name
    result['metadata_sha256'] = hashlib.sha256((directory/'session.json').read_bytes()).hexdigest()
    result['demonstration_complete'] = meta.get('demonstration_complete', False)
    result['manual_interval'] = {'from_s': from_s, 'to_s': to_s}
    result['sha256'] = digest(result)
    return result


def sample(rows, stamp, *, grip=False):
    times = [r['timestamp_ns'] for r in rows]
    index = bisect.bisect_right(times, stamp)-1
    if index < 0 or stamp > times[-1]: raise ValueError('不能外推缺失的控制目标')
    a = rows[index]
    if a['timestamp_ns'] == stamp: return dict(a['positions']), a.get('profile')
    b = rows[index+1]
    if grip and a['profile'] != b['profile']:
        # Position profiles can change at exact frames; do not interpolate force/current/mode.
        return dict(a['positions']), a['profile']
    f = (stamp-a['timestamp_ns'])/(b['timestamp_ns']-a['timestamp_ns'])
    return {n: a['positions'][n]+f*(b['positions'][n]-a['positions'][n]) for n in a['positions']}, a.get('profile')


def prepare(source, contract, *, speed=.5):
    if speed not in (.5, 1.): raise ValueError('只支持 0.5 倍或原速')
    if source.get('model_sha256') != MODEL or contract.get('model_sha256') != MODEL: raise ValueError('模型不匹配')
    if source.get('sha256') != digest({k:v for k,v in source.items() if k != 'sha256'}): raise ValueError('源轨迹摘要不匹配')
    rebuilt = tracks_from_events(source['tracks'], max_gap_s=source['max_gap_s'])
    if any(len(rows) < 2 for rows in rebuilt['tracks'].values()): raise ValueError('; '.join(rebuilt['issues']))
    start, end = rebuilt['common_interval_ns']
    selection = source.get('manual_interval', {})
    begin = finite(selection.get('from_s', 0.))
    finish = selection.get('to_s')
    if begin < 0 or (finish is not None and finite(finish) <= begin): raise ValueError('无效截取区间')
    original_start = start
    start += round(begin*1e9)
    if finish is not None: end = min(end, original_start+round(finish*1e9))
    if start >= end: raise ValueError('录制区间为空')
    duration = (end-start)/1e9/speed
    if duration > contract['max_duration_s']: raise ValueError('回放时长超过限制')
    motion, initial, final, blockers, stats = {}, {}, {}, [], {}
    for group, names in GROUPS.items():
        rows = source['tracks'][group]; grip = group.endswith('_grip')
        first, profile = sample(rows, start, grip=grip)
        last, last_profile = sample(rows, end, grip=grip)
        selected = [{'timestamp_ns': start, 'positions': first, 'profile': profile}]
        selected += [r for r in rows if start < r['timestamp_ns'] < end]
        selected.append({'timestamp_ns': end, 'positions': last, 'profile': last_profile})
        # Check gaps in the explicitly selected interval, not unrelated earlier data.
        covering = [r for r in rows if start <= r['timestamp_ns'] <= end]
        before = [r for r in rows if r['timestamp_ns'] < start]
        after = [r for r in rows if r['timestamp_ns'] > end]
        if before: covering.insert(0,before[-1])
        if after: covering.append(after[0])
        if any((b['timestamp_ns']-a['timestamp_ns'])/1e9 > source['max_gap_s'] for a,b in zip(covering,covering[1:])):
            raise ValueError('选定区间有控制目标缺口：'+group)
        frames = []
        max_speed = {n: 0. for n in names}
        for r in selected:
            q = r['positions']
            if grip:
                values = position_command(q[names[0]], r['profile'])
            else:
                values = [q[n] for n in names]
                for n in names:
                    limit = contract['limits'][n]
                    if not limit['lower'] <= q[n] <= limit['upper']: raise ValueError('超出关节位置限制：'+n)
            frames.append({'t': (r['timestamp_ns']-start)/1e9/speed, 'q': values})
        for a,b in zip(selected, selected[1:]):
            dt = (b['timestamp_ns']-a['timestamp_ns'])/1e9/speed
            for n in names:
                velocity = abs(b['positions'][n]-a['positions'][n])/dt
                max_speed[n] = max(max_speed[n], velocity)
                limit = min(a['profile']['vel'], b['profile']['vel']) if grip else contract['limits'][n]['velocity']
                if limit <= 0:
                    blockers.append('缺少经核实的运动速度限制：'+n)
                elif velocity > limit+1e-9: raise ValueError('超出速度限制：'+n)
        motion[group] = frames; initial.update(first); final.update(last)
        stats[group] = {'frames': len(frames), 'max_velocity': max_speed}
    plan = {'schema': 'cruzr_fullbody_plan_v1', 'model_sha256': MODEL, 'kind': 'replay',
            'source_sha256': source['sha256'], 'source_interval_ns': [start,end], 'speed': speed,
            'duration_s': duration, 'initial_command': initial, 'final_command': final,
            'tracks': motion, 'statistics': stats, 'loop_num': 1,
            'controller': 'manipulation_controller', 'times_s': [0., duration],
            'action_task': 'outline_sdk_play', 'action_endpoint': '/mc/action/outline_sdk_play',
            'arguments': {'robot': 'utars_with_grip', 'loop_num': 1},
            'motion_data': {'robot': 'Utars', **motion},
            'body_commands_included': True, 'gripper_commands_included': True,
            'interpolation': 'only shared interval boundaries; each component retains its own source timeline',
            'blockers': sorted(set(blockers)),
            'execution_blockers': ['全身播放器时序、夹爪停止和终点保持待实机验收',
                                   '全身起点过渡与碰撞路径待现场验收'], 'live_accepted': False}
    plan['sha256'] = digest(plan)
    return plan


def validate(plan, contract):
    """Recheck every serialized target before the native worker can submit a goal."""
    if plan.get('schema') != 'cruzr_fullbody_plan_v1' or plan.get('model_sha256') != MODEL:
        raise ValueError('全身计划标识不匹配')
    if plan.get('sha256') != digest({k:v for k,v in plan.items() if k != 'sha256'}): raise ValueError('全身计划摘要不匹配')
    if contract.get('schema') != 'cruzr_fullbody_contract_v1': raise ValueError('必须使用全身执行约束')
    if plan['arguments'] != {'robot':'utars_with_grip','loop_num':1} or plan.get('loop_num') != 1:
        raise ValueError('全身回放只允许单次执行')
    if plan.get('kind') != 'replay' or plan.get('action_endpoint') != '/mc/action/outline_sdk_play':
        raise ValueError('无效执行接口')
    if plan['motion_data'] != {'robot':'Utars',**plan['tracks']} or set(plan['tracks']) != set(GROUPS):
        raise ValueError('全身原生数据格式不匹配')
    duration = finite(plan['duration_s'])
    if not 0 < duration <= contract['max_duration_s'] or plan['times_s'] != [0.,duration]:
        raise ValueError('无效执行时长')
    from native_gripper_codec import decode_frame
    for group,names in GROUPS.items():
        frames=plan['tracks'][group];grip=group.endswith('_grip')
        if not 2 <= len(frames) <= 200000 or frames[0]['t'] != 0 or frames[-1]['t'] != duration:
            raise ValueError('无效部件轨迹范围：'+group)
        previous=None
        for frame in frames:
            t=finite(frame['t']);q=frame['q']
            if grip:
                profile=decode_frame(q);position_command(profile['pos'],profile);values=[profile['pos']]
            else:
                if len(q)!=len(names):raise ValueError('关节维数不匹配')
                values=[finite(v) for v in q]
            for n,v in zip(names,values):
                if not grip and not contract['limits'][n]['lower'] <= v <= contract['limits'][n]['upper']:
                    raise ValueError('关节位置越界：'+n)
            if previous:
                dt=t-previous[0]
                if dt<=0:raise ValueError('时间戳未严格递增')
                for n,v,old in zip(names,values,previous[1]):
                    limit=min(profile['vel'],previous[2]) if grip else contract['limits'][n]['velocity']
                    if limit<=0 or abs(v-old)/dt>limit+1e-9:raise ValueError('回放速度越界：'+n)
            previous=(t,values,profile['vel'] if grip else 0)
        for label,frame in [('initial_command',frames[0]),('final_command',frames[-1])]:
            values=[frame['q'][5]] if grip else frame['q']
            if any(abs(plan[label][n]-v)>1e-9 for n,v in zip(names,values)):raise ValueError('端点与轨迹不一致')
    return plan


def preparation_path(start, target, limits, *, minimum_s=3., period_s=.02):
    """Synchronized smoothstep, bounded at half verified velocity; requires later collision checks."""
    if set(start) != set(target) or not set(start) <= set(limits): raise ValueError('全身起点状态或速度限制缺失')
    duration = minimum_s
    for n in start:
        a,b = finite(start[n]),finite(target[n]); limit = limits[n]
        if not limit['lower'] <= a <= limit['upper'] or not limit['lower'] <= b <= limit['upper']:
            raise ValueError('准备路径位置越界：'+n)
        v = finite(limit['velocity'])
        if v <= 0: raise ValueError('准备路径缺少有效速度限制：'+n)
        duration = max(duration, 3*abs(b-a)/v)
    if duration > 60: raise ValueError('起点过渡超过一分钟，请检查起点')
    count = math.ceil(duration/period_s)
    return [{'t': duration*i/count, 'positions': {n: start[n]+(target[n]-start[n])*(3*(i/count)**2-2*(i/count)**3)
                                               for n in start}} for i in range(count+1)]


def prepare_start(plan, snapshot, contract):
    """Build a separate, explicitly requested start transition. Never auto-prepend to replay."""
    validate(plan,contract)
    if snapshot.get('model_sha256') != MODEL or snapshot.get('ready') is not True or snapshot.get('gripper_ready') is not True:
        raise ValueError('全身关节和夹爪状态尚未就绪')
    if snapshot.get('active_goal_ids'): raise ValueError('必须先结束遥操和其他机器人动作')
    if snapshot.get('reference_source') != 'published native command; never encoder reseeding':
        raise ValueError('缺少原生控制目标参考')
    start={**snapshot['q_command'],**snapshot['q_gripper_command']}
    names={n for ns in GROUPS.values() for n in ns}
    if set(start) != names: raise ValueError('起点状态通道不完整')
    limits=dict(contract['limits'])
    for group in ('left_grip','right_grip'):
        name=GROUPS[group][0];profile=snapshot['gripper_commands'][name]
        position_command(start[name],profile)
        limits[name]={'lower':0.,'upper':.05,'velocity':profile['vel']}
    rows=preparation_path(start,plan['initial_command'],limits)
    tracks={}
    for group,ns in GROUPS.items():
        grip=group.endswith('_grip')
        tracks[group]=[{'t':r['t'],'q':position_command(r['positions'][ns[0]],snapshot['gripper_commands'][ns[0]]) if grip
                        else [r['positions'][n] for n in ns]} for r in rows]
    out={**plan,'purpose':'explicit_start_preparation','source_sha256':plan['sha256'],
         'duration_s':rows[-1]['t'],'times_s':[0.,rows[-1]['t']],
         'initial_command':start,'final_command':dict(plan['initial_command']),
         'tracks':tracks,'motion_data':{'robot':'Utars',**tracks},
         'statistics':{},'collision_path_verified':False,'live_accepted':False}
    out.pop('sha256',None);out['sha256']=digest(out)
    return validate(out,contract)

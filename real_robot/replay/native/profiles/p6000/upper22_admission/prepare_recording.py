"""Build and collision-check an Upper22 recording bundle offline on xjmy."""
import argparse
import hashlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET

from fullbody import GROUPS, MODEL, digest
from upper22 import ZERO_CHASSIS_VELOCITY
from upper22_trial import compile_trial


MODEL_ROOT = Path('/home/ubuntu/miaoyi/cruzr_s2_own_ik/cruzr_s2_description')
BODY = ('left_arm', 'right_arm', 'head', 'waist', 'lifter')
PLAN_NAMES = ('initial', 'return', 'playback', 'initial_return')


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def save(path, value):
    raw = (json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n').encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def entry(plan, issued, grips, source, identity):
    return {'plan': plan, 'issued': issued, 'grip_commands': grips, 'source_sha256': source['sha256'],
            'guard_release_id': identity['release_id']}


def build(episode, live, output, native_arm_limits):
    meta = read(episode / 'session.json')
    marker = read(episode / 'upper22_preparation.json')
    if (marker.get('state') != 'ready' or marker.get('session') != episode.name or
            meta.get('validation_only') is not False or meta.get('data_complete') is not True or
            meta.get('demonstration_complete') is not True):
        raise ValueError('录制未完成或离线准备未就绪')
    derived = episode / 'derived' / marker['job']
    source = read(derived / 'source.json')
    preview = read(derived / 'preview.json')
    identity = live['identity']
    issued = live['positions']
    grips = live['grips']
    flags = live['guard_flags']
    if (not live.get('fresh') or not identity.get('release_id') or not flags.get('leased') or
            not flags.get('native_common_safety_verified') or flags.get('native_upper22_grip_observed') != [True, True] or
            any(flags.get(key) is not False for key in ('owner_live', 'fault', 'native_replay_active', 'factory_action_active')) or
            any(abs(pos-live['feedback'][name]) > .02 for name,pos in issued.items())):
        raise ValueError('本体未处于通过核对的原生保持状态')
    if (source.get('session') != episode.name or source.get('sha256') != preview.get('source_sha256') or
            source.get('metadata_sha256') != hashlib.sha256((episode / 'session.json').read_bytes()).hexdigest() or
            source.get('model_sha256') != MODEL or preview.get('speed') != 1. or preview.get('blockers') or
            source.get('manual_interval') != {'from_s': 0.0, 'to_s': None} or
            source.get('head_policy') != 'hold_at_start' or source.get('grip_policy') != 'cruzr_pico_mode0_slew' or
            source.get('sha256') != digest({k: v for k, v in source.items() if k != 'sha256'})):
        raise ValueError('录制来源或整段原速预检摘要不匹配')
    chassis_velocity = preview.get('chassis_velocity_rad_s')
    if preview.get('chassis') != 'excluded' or chassis_velocity != ZERO_CHASSIS_VELOCITY:
        raise ValueError(f'22 路回放需要双轮零速目标，预览读数 {chassis_velocity}')
    wheel = preview['recorded_chassis_check']

    initial = compile_trial(source, issued, grips, reviewed_start=issued, native_arm_limits=native_arm_limits,
                            path_preflight=True, speed=1.)
    end = {name: initial['final_command'][name] for name in issued}
    if any(initial['final_command'][name] != grip['pos'] for name, grip in grips.items()):
        raise ValueError('录制终点夹爪不能按原生保持规则交接')
    returning = compile_trial(source, end, grips, reviewed_start=end, start_only=True,
                              native_arm_limits=native_arm_limits, path_preflight=True, speed=1.)
    target = {name: returning['final_command'][name] for name in issued}
    playback = compile_trial(source, target, grips, reviewed_start=target, native_arm_limits=native_arm_limits,
                             path_preflight=True, speed=1.)
    initial_return = compile_trial(source, issued, grips, reviewed_start=issued, start_only=True,
                                   native_arm_limits=native_arm_limits, path_preflight=True, speed=1.)
    if initial_return['final_command'] != returning['final_command']:
        raise ValueError('两条归位过渡的录制首帧目标不一致')
    plans = [initial, returning, playback, initial_return]
    # The initial C++ writer frame uses yaw, then pitch, for the head.
    for name, plan in zip(PLAN_NAMES, plans, strict=True):
        plan['chassis_velocity_rad_s'] = dict(chassis_velocity)
        (output / (name + '.wire')).write_text(plan['plan_text'], encoding='ascii')
    save(output / 'source.json', source)
    returns = [entry(initial_return, issued, grips, source, identity)]
    if end != issued:
        returns.append(entry(returning, end, grips, source, identity))
    return plans, {
        'schema': 'cruzr_upper22_recording_review_v1', 'session': source['session'], 'sha256': source['sha256'],
        'manual_interval': source['manual_interval'], 'speed': 1.,
        'guard_release_id': identity['release_id'], 'guard_identity': identity,
        'reviewed_start': issued, 'desktop_return_from': [row['issued'] for row in returns],
        'desktop_initial_return_from': issued, 'desktop_return_targets': [target],
        'desktop_plan_sha256': save(output / 'prepared.json', entry(initial, issued, grips, source, identity)),
        'desktop_return_sha256': save(output / 'return.json', {
            'returns': returns,
            'playbacks': [entry(playback, target, grips, source, identity)],
        }),
    }, wheel


def collision_model():
    import mujoco

    model_text = (MODEL_ROOT / 'urdf/cruzr_s2_v1/cruzr_s2_v1.urdf').read_bytes()
    if hashlib.sha256(model_text).hexdigest() != MODEL:
        raise ValueError('碰撞模型与本体轨迹模型不匹配')
    root = ET.fromstring(model_text)
    for link in root.findall('link'):
        for visual in link.findall('visual'):
            link.remove(visual)
    for mesh in root.findall('.//mesh'):
        resource = mesh.get('filename')
        prefix = 'package://cruzr_s2_description/'
        if not resource.startswith(prefix):
            raise ValueError('模型网格路径不匹配')
        mesh.set('filename', str(MODEL_ROOT / resource.removeprefix(prefix)))
    addon = root.find('mujoco')
    if addon is None:
        addon = ET.SubElement(root, 'mujoco')
    compiler = addon.find('compiler')
    if compiler is None:
        compiler = ET.SubElement(addon, 'compiler')
    compiler.attrib.update(discardvisual='true', strippath='false', fusestatic='false')
    model = mujoco.MjModel.from_xml_string(ET.tostring(root, encoding='unicode'))
    return mujoco, model, mujoco.MjData(model)


def scan(plans, issued, *, cached_blocks=None):
    import numpy as np

    mujoco, model, data = collision_model()
    names = [name for group in BODY for name in (GROUPS[group][::-1] if group == 'head' else GROUPS[group])]
    joints = [model.jnt_qposadr[model.joint(name).id] for name in names]
    fingers = [model.jnt_qposadr[model.joint(f'{side}_finger{i}_joint').id] for side in 'LR' for i in (1, 2)]
    geom_links = [model.body(int(i)).name for i in model.geom_bodyid]

    def contacts(q, finger):
        data.qpos[:] = model.qpos0
        data.qpos[joints] = q
        data.qpos[fingers] = finger * 2
        mujoco.mj_forward(model, data)
        hits = {}
        for i in range(data.ncon):
            contact = data.contact[i]
            if contact.dist < 0:
                pair = tuple(sorted(geom_links[j] for j in contact.geom))
                hits[pair] = min(hits.get(pair, 0.), float(contact.dist))
        return hits

    # Contact minima are independent of the hold pose used for comparison.
    # Keep the exact sampled joint positions in the cache key, and compare
    # cached minima against a freshly computed baseline every time.
    def minima(poses, finger):
        deepest = {}
        for offset, q in enumerate(poses):
            for pair, depth in contacts(q, finger).items():
                if depth < deepest.get(pair, (0., 0))[0]:
                    deepest[pair] = (depth, offset)
        return [[*pair, depth, offset] for pair, (depth, offset) in deepest.items()]

    previous = dict(cached_blocks or {})
    used = {}
    report = []
    initial = np.array([issued[name] for name in names])
    probes = ((0., 0.), (.025, -.025), (-.025, .025))
    baselines = {finger: contacts(initial, finger) for finger in probes}
    for label, plan in zip(PLAN_NAMES, plans, strict=True):
        tracks = plan['motion_data']
        series = [(np.array([row['t'] for row in tracks[g]]), np.array([row['q'] for row in tracks[g]]).T)
                  for g in BODY]
        times = np.unique(np.concatenate([np.arange(0., plan['duration_s'], .01), *(t for t, _ in series)]))
        path = np.array([np.interp(times, t, q) for t, columns in series for q in columns]).T
        boundary = int(np.searchsorted(times, plan.get('transition_s', 0.)))
        blocks = []
        for lo, hi in ((0, boundary), (boundary, len(times))):
            for start in range(lo, hi, 256):
                poses = np.ascontiguousarray(path[start:min(hi, start + 256)], dtype='<f8')
                blocks.append((start, poses, hashlib.sha256(poses).hexdigest()))
        for index, finger in enumerate(probes):
            baseline = baselines[finger]
            new = {}
            worsened = 0.
            reused = 0
            for start, poses, fingerprint in blocks:
                key = f'{index}:{fingerprint}'
                rows = used.get(key, previous.get(key)) if cached_blocks is not None else None
                if rows is None:
                    rows = minima(poses, finger)
                else:
                    reused += len(poses)
                if cached_blocks is not None:
                    used[key] = rows
                for first, second, depth, offset in rows:
                    pair = (first, second)
                    if pair not in baseline and depth < new.get(pair, (0., 0.))[0]:
                        new[pair] = (depth, float(times[start + offset]))
                    if pair in baseline:
                        worsened = max(worsened, baseline[pair] - depth)
            report.append({'path': label, 'samples': len(times), 'reused_samples': reused, 'finger_probe_m': finger,
                           'new_mm': [[pair, round(depth * 1000, 5), stamp] for pair, (depth, stamp) in new.items()],
                           'worsened_mm': round(worsened * 1000, 5)})
    if cached_blocks is not None:
        cached_blocks.clear()
        cached_blocks.update(used)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('episode', type=Path)
    parser.add_argument('live', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--native-arm-limits', required=True, type=Path)
    parser.add_argument('--build-only', action='store_true')
    args = parser.parse_args()
    args.output.mkdir()
    live = read(args.live)
    limits = read(args.native_arm_limits)
    if limits.get('guard_release_id') != live['identity']['release_id']:
        raise ValueError('离线关节限位与当前本体写入保护版本不匹配')
    plans, approval, wheel = build(args.episode, live, args.output, limits['joints'])
    if args.build_only:
        save(args.output / 'draft.json', approval)
    else:
        collisions = scan(plans, live['positions'])
        blocked = [entry for entry in collisions if entry['new_mm'] or entry['worsened_mm'] > .01]
        report = {k: approval[k] for k in ('session', 'speed', 'guard_identity', 'desktop_plan_sha256', 'desktop_return_sha256')}
        report.update(source_sha256=approval['sha256'], state='blocked' if blocked else 'passed',
                      collisions=collisions, recorded_chassis=wheel, model_sha256=MODEL,
                      chassis_velocity_rad_s=plans[0]['chassis_velocity_rad_s'],
                      duration_s={label: plan['duration_s'] for label, plan in zip(PLAN_NAMES, plans, strict=True)})
        if blocked:
            report['message'] = '模型碰撞检查发现新增接触或原有接触加深'
        report_sha256 = save(args.output / 'preflight.json', report)
        if not blocked:
            save(args.output / 'approval.json', {**approval, 'preflight_sha256': report_sha256})
        print(json.dumps(report, ensure_ascii=False), flush=True)

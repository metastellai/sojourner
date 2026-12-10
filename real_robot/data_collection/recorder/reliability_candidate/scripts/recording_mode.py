"""Switch recorders only. Never switch hardware controllers or send motion commands."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import urllib.request

RUNTIME = Path('/home/ubuntu/zihan/cruzr_pico_runtime')
DATA = Path('/home/ubuntu/zihan/data/cruzr_pico/episodes')
OLD_DATA = Path('/home/ubuntu/miaoyi/data/teleop_blackbox')
OLD = 'cruzr-teleop-blackbox.service'
NEW = 'cruzr-pico-recorder.service'
WEB = 'cruzr-pico-web.service'
PREVIEW = 'cruzr-pico-web-preview.service'


def ensure_factory_b_retired():
    command=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=4','walker@192.168.11.2',
             'systemctl show cruzr-native-B-recording.service --property=ActiveState,SubState,MainPID,UnitFileState']
    reply=subprocess.run(command,capture_output=True,text=True,timeout=10)
    state=dict(line.split('=',1) for line in reply.stdout.splitlines() if '=' in line)
    if (reply.returncode != 0 or state.get('ActiveState') not in ('inactive','failed')
            or state.get('SubState') not in ('dead','failed') or state.get('MainPID') != '0'
            or state.get('UnitFileState') not in ('disabled','masked')):
        raise RuntimeError('无法确认旧原厂B录制器无进程且禁用，拒绝并行启动：'+reply.stdout.strip())


def systemctl(*args, check=True):
    return subprocess.run(['systemctl', '--user', *args], text=True,
                          capture_output=True, check=check, timeout=150)


def active(unit):
    state = systemctl('show', unit, '--property=ActiveState', '--value', check=False).stdout.strip()
    return state in ('active', 'activating', 'deactivating', 'reloading')


def read_status(root):
    try:
        return json.loads((root/'status.json').read_text())
    except (OSError, ValueError):
        return {}


def ensure_idle(unit, root):
    if not active(unit):
        return
    status = read_status(root)
    age = (time.time_ns()-status.get('updated_wall_ns', 0))/1e9
    if not 0 <= age < 8 or status.get('stopped'):
        raise RuntimeError(f'{unit}: 状态过期，拒绝盲目切换；请先检查服务日志。')
    if status.get('recording') is not False or status.get('phase') in ('recording', 'saving'):
        raise RuntimeError(f'{unit}: 正在录制或保存，请先结束并等待保存完成。')


def pinned_release():
    release = Path((RUNTIME/'recording-release.txt').read_text().strip()).resolve()
    if not release.is_relative_to((RUNTIME/'releases').resolve()):
        raise RuntimeError('发布目录不在 runtime/releases 中')
    manifest = json.loads((release/'release.json').read_text())
    for name, expected in manifest['files'].items():
        path = (release/name).resolve()
        if not path.is_relative_to(release) or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise RuntimeError('发布文件校验失败: '+name)
    return release


def install_units(release):
    units = Path.home()/'.config/systemd/user'
    units.mkdir(parents=True, exist_ok=True)
    commands = {
        NEW: f'/bin/bash {release}/scripts/cruzr-pico record -- --root {DATA} --record-mode manual-b --live-pico-new --camera-profile three-color --camera-max-hz 0',
        WEB: f'/bin/bash {release}/scripts/cruzr-pico web --root {DATA} --port 8878',
    }
    for name, command in commands.items():
        conflicts = '' if name == NEW else f'Conflicts={PREVIEW}\n'
        content = ('[Unit]\nDescription=CRUZR unified local capture '+name+'\n'+conflicts+
                   '\n[Service]\nType=simple\nExecStartPre=/usr/bin/python3 '+str(release)+'/scripts/verify_capture_release.py\nExecStart='+command+
                   '\nRestart=on-failure\nRestartSec=5\nTimeoutStopSec=120\nKillMode=mixed\nUMask=0077\n'+
                   'Environment=PYTHONDONTWRITEBYTECODE=1\n\n[Install]\nWantedBy=default.target\n')
        target = units/name
        tmp = target.with_suffix('.tmp')
        tmp.write_text(content)
        tmp.replace(target)
    systemctl('daemon-reload')


def wait_recorder():
    deadline = time.monotonic()+45
    while time.monotonic() < deadline:
        status = read_status(DATA)
        group = systemctl('show', NEW, '--property=ControlGroup', '--value').stdout.strip()
        try:
            belongs = bool(group) and any(line.endswith(':'+group) for line in
                Path('/proc/'+str(int(status.get('pid',0)))+'/cgroup').read_text().splitlines())
        except (OSError, ValueError, TypeError):
            belongs = False
        if (active(NEW) and belongs
                and (time.time_ns()-status.get('updated_wall_ns', 0))/1e9 < 4
                and not status.get('stopped') and (DATA/'control.sock').exists()):
            return
        if not active(NEW):
            raise RuntimeError('新版录制器退出，请查看 journalctl --user -u '+NEW+' -n 60')
        time.sleep(.5)
    raise RuntimeError('新版录制器启动超时')


def switch_new():
    release = pinned_release()
    if shutil.disk_usage(DATA).free < 20*1024**3:
        raise RuntimeError('磁盘剩余不足 20 GiB')
    # Read-only factory mapper verification, before stopping the old service.
    sys.path.insert(0, str(release/'src/cruzr_pico/recording'))
    from capture_profile import verify_live_pico
    verify_live_pico()
    ensure_factory_b_retired()
    ensure_idle(NEW, DATA)
    old_active, preview_active = active(OLD), active(PREVIEW)
    if active(NEW):
        raise RuntimeError('新版已经运行；使用 status 检查，无需重复切换。')
    install_units(release)
    try:
        systemctl('start', NEW)
        wait_recorder()
        systemctl('stop', PREVIEW)
        systemctl('start', WEB)
        deadline = time.monotonic()+10
        while True:
            try:
                with urllib.request.urlopen('http://127.0.0.1:8878/api/status', timeout=2) as response:
                    value = json.load(response)
                if value.get('recorder', {}).get('fresh') and active(WEB):
                    break
            except (OSError, ValueError):
                pass
            if time.monotonic() > deadline:
                raise RuntimeError('正式网页未连接到新版录制器')
            time.sleep(.5)
    except Exception:
        systemctl('stop', WEB, NEW, check=False)
        if preview_active:
            systemctl('start', PREVIEW)
        print('新版启动失败，已尝试恢复切换前的旧录制/预览服务。', file=sys.stderr)
        raise
    systemctl('enable',NEW,WEB)
    print('统一录制器已启动；尚未开始录制。网页端口8878，数据目录 '+str(DATA))
    print('B与网页共用同一个录制状态；断开遥操会保存当前段。实机回放仍禁用。')


def switch_old():
    raise RuntimeError('旧B录制入口已退役；不自动恢复双录制器。诊断黑匣子独立保留。')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['new', 'old', 'status'])
    args = parser.parse_args()
    if args.mode == 'status':
        for unit, root in [(OLD, OLD_DATA), (NEW, DATA)]:
            state = read_status(root)
            print(json.dumps({'unit': unit, 'active': active(unit),
                              'recording': state.get('recording'), 'session': state.get('session'),
                              'status_age_s': (time.time_ns()-state.get('updated_wall_ns',0))/1e9}, ensure_ascii=False))
        print('formal_web_active:', active(WEB), 'preview_active:', active(PREVIEW))
        return
    RUNTIME.mkdir(parents=True, exist_ok=True)
    DATA.mkdir(parents=True, exist_ok=True)
    # Same lock used by the recorder and web jobs: no capture/replay job can start mid-switch.
    with (RUNTIME/'recording-switch.lock').open('a') as switch_lock, (DATA/'.activity.lock').open('a') as activity:
        fcntl.flock(switch_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(activity, fcntl.LOCK_EX | fcntl.LOCK_NB)
        switch_new() if args.mode == 'new' else switch_old()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('切换未完成: '+str(error), file=sys.stderr)
        sys.exit(1)

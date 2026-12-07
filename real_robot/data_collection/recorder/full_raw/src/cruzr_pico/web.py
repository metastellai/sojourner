"""LAN console. HTTP never publishes robot commands; recorder owns state changes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import fcntl
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sys
import threading
import time
from urllib.parse import urlsplit,parse_qs

from .dataset import check_episode
from .recording.control_socket import request
from .training_profile import capture_contract


def read_json(path, fallback=None):
    try: return json.loads(Path(path).read_text())
    except (OSError, ValueError): return {} if fallback is None else fallback


class Console:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.owner = None
        self.owner_until = 0
        self.clients = {}
        self.job = None
        self.executor = ThreadPoolExecutor(max_workers=1)

    def client(self, cookie):
        with self.lock:
            if cookie not in self.clients:
                cookie = secrets.token_urlsafe(32)
                self.clients[cookie] = secrets.token_urlsafe(32)
            return cookie, self.clients[cookie]

    def claim(self, client):
        with self.lock:
            if self.owner != client and self.owner_until > time.monotonic():
                raise ValueError('另一页面正在控制；本页面可以查看状态')
            self.owner = client; self.owner_until = time.monotonic()+15

    def authorize(self, client):
        with self.lock:
            if self.owner != client or self.owner_until <= time.monotonic(): raise ValueError('请先取得操作权')
            self.owner_until = time.monotonic()+15

    def episode(self, name):
        if not isinstance(name, str) or not re.fullmatch(r'teleop_\d{8}_\d{6}_[0-9a-f]{8}', name):
            raise ValueError('无效数据编号')
        path = self.root/name
        if path.is_symlink() or path.resolve().parent != self.root or not path.is_dir(): raise ValueError('数据不存在')
        meta = read_json(path/'session.json')
        if meta.get('session') != name or meta.get('schema') != 'cruzr_teleop_blackbox_v1': raise ValueError('非本项目录制数据')
        return path

    @contextmanager
    def exclusive(self):
        with (self.root/'.activity.lock').open('a') as lock:
            try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError: raise ValueError('录制或回放操作正在进行')
            yield

    def status(self, client):
        status = read_json(self.root/'status.json', {'phase': 'not_started'})
        age = (time.time_ns()-status.get('updated_wall_ns', 0))/1e9
        budget=20 if status.get('phase') in ('checking_identity','saving') else 4
        fresh = 0 <= age < budget and not status.get('stopped')
        if not fresh: status['phase'] = 'unknown'
        status['fresh'] = fresh
        status['status_age_s'] = age
        status['free_bytes'] = shutil.disk_usage(self.root).free
        previews = {c: read_json(self.root/'preview'/(c+'.json')) for c in ('stereo','wrist_left','wrist_right')}
        with self.lock:
            return {'recorder': status, 'previews': previews, 'job': self.job,
                    'control': self.owner == client and self.owner_until > time.monotonic(),
                    'live_replay_accepted': False,
                    'capture_training_contract': capture_contract(),
                    'replay_notice': '全身轨迹可离线导出检查；起点过渡、控制交接与实机停止尚未验收，暂不发送机器人动作'}

    def episodes(self):
        result = []
        for path in self.root.glob('teleop_*/session.json'):
            if path.parent.is_symlink(): continue
            m = read_json(path)
            if m.get('session') != path.parent.name: continue
            export=read_json(path.parent/'lerobot_export_v5.json',
                             read_json(path.parent/'lerobot_export.json', {'state':'not_exported'}))
            export={k:export[k] for k in ('state','training_ready','frames','quality_summary','error','output') if k in export}
            result.append({**{k:m.get(k) for k in ('session','phase','started_wall_ns','finished_wall_ns',
                'stop_requested_wall_ns','demonstration_complete','data_complete','stop_reason','camera_profile')},
                'training_export': export})
        return sorted(result, key=lambda m:m.get('started_wall_ns', 0), reverse=True)[:200]

    def start_job(self, action, name, speed):
        path = self.episode(name)
        with self.lock:
            if self.job and self.job['state'] == 'running': raise ValueError('已有检查任务正在运行')
            job = {'id': secrets.token_hex(8), 'action': action, 'session': name, 'state': 'running'}
            self.job = job
        def work():
            try:
                with self.exclusive():
                    if action == 'check': result = check_episode(path)
                    else:
                        if read_json(path/'session.json').get('capture_training_contract',{}).get('training',{}).get('base_action_source') or read_json(path/'session.json').get('capture_training_contract',{}).get('schema') in ('cruzr_capture_training_v3_native_base','cruzr_capture_training_v4_published_action','cruzr_capture_training_v5_matched_vectors'):
                            raise ValueError('该记录包含底盘轮速；移动全身回放尚未验收，不能用只含上半身的旧计划代替')
                        native = Path(__file__).parent/'native'
                        if str(native) not in sys.path: sys.path.insert(0, str(native))
                        from fullbody import export_episode, prepare
                        contract = read_json(native/'fullbody_contract.json')
                        source = export_episode(path)
                        folder = path/'derived'/job['id']; folder.mkdir(parents=True)
                        (folder/'source.json').write_text(json.dumps(source, ensure_ascii=False, allow_nan=False))
                        result = prepare(source, contract, speed=speed)
                        (folder/'plan.json').write_text(json.dumps(result, ensure_ascii=False, allow_nan=False))
                        result = {k:v for k,v in result.items() if k != 'tracks'}
                        result['output'] = str(folder)
                    with self.lock: job.update(state='finished', result=result)
            except Exception as error:
                with self.lock: job.update(state='failed', error=str(error))
            finally:
                folder = self.root.parent/'jobs'; folder.mkdir(exist_ok=True)
                (folder/(job['id']+'.json')).write_text(json.dumps(job, ensure_ascii=False, indent=2))
        self.executor.submit(work)
        return {'ok': True, 'job_id': job['id']}


def handler_for(console):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args): pass

        def respond(self, value, code=200, content_type='application/json; charset=utf-8', cookie=None):
            data = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
            self.send_response(code)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; frame-ancestors 'none'")
            if cookie: self.send_header('Set-Cookie', f'cruzr_client={cookie}; HttpOnly; SameSite=Strict; Path=/')
            self.end_headers(); self.wfile.write(data)

        def identity(self):
            cookie = SimpleCookie(self.headers.get('Cookie',''))
            token = cookie.get('cruzr_client')
            return console.client(token.value if token else None)

        def do_GET(self):
            try:
                path = urlsplit(self.path).path
                client, csrf = self.identity()
                if path == '/api/session': return self.respond({'csrf': csrf}, cookie=client)
                if path == '/api/status': return self.respond(console.status(client))
                if path == '/api/episodes': return self.respond(console.episodes())
                if path == '/api/frames':
                    params=parse_qs(urlsplit(self.path).query)
                    folder=console.episode(params.get('session',[''])[0])
                    streams={c:sorted(int(f.stem) for f in (folder/'preview'/c).glob('*.jpg') if f.stem.isdigit())
                             for c in ('stereo','wrist_left','wrist_right')}
                    return self.respond({'session':folder.name,'streams':streams,
                                         'started_wall_ns':read_json(folder/'session.json').get('started_wall_ns')})
                frame=re.fullmatch(r'/episode/(teleop_\d{8}_\d{6}_[0-9a-f]{8})/(stereo|wrist_left|wrist_right)/(\d{16,20})\.jpg',path)
                if frame:
                    file=console.episode(frame[1])/'preview'/frame[2]/(frame[3]+'.jpg')
                    if file.is_file():return self.respond(file.read_bytes(),content_type='image/jpeg')
                if path in ('/','/app.js','/style.css'):
                    file = {'/':'index.html','/app.js':'app.js','/style.css':'style.css'}[path]
                    typ = {'/':'text/html','/app.js':'text/javascript','/style.css':'text/css'}[path]
                    return self.respond((Path(__file__).parent/'web_static'/file).read_bytes(), content_type=typ+'; charset=utf-8')
                match = re.fullmatch(r'/preview/(stereo|wrist_left|wrist_right)\.jpg',path)
                if match:
                    file = console.root/'preview'/(match[1]+'.jpg')
                    if file.is_file(): return self.respond(file.read_bytes(), content_type='image/jpeg')
                self.respond({'error':'不存在'},404)
            except Exception as error: self.respond({'error':str(error)},400)

        def do_POST(self):
            try:
                client, csrf = self.identity()
                origin = self.headers.get('Origin')
                if origin and origin != 'http://'+self.headers.get('Host',''): raise ValueError('拒绝跨站请求')
                if not secrets.compare_digest(self.headers.get('X-CSRF-Token',''),csrf): raise ValueError('请刷新页面后重试')
                size = int(self.headers.get('Content-Length',0))
                if not 0 < size < 8192: raise ValueError('无效请求长度')
                body = json.loads(self.rfile.read(size))
                action = body.get('action')
                if self.path != '/api/control': raise ValueError('不存在的接口')
                if action in ('claim','heartbeat'):
                    (console.claim if action == 'claim' else console.authorize)(client)
                    return self.respond({'ok':True})
                console.authorize(client)
                if action in ('start','stop'):
                    if not console.status(client)['recorder']['fresh']: raise ValueError('录制器离线或状态过期')
                    return self.respond(request(console.root/'control.sock', action,
                                                capture_confirmed=body.get('capture_confirmed') is True or body.get('stationary_confirmed') is True))
                if action in ('check','plan'):
                    return self.respond(console.start_job(action,body.get('session'),body.get('speed',.5)))
                if action == 'delete':
                    with console.exclusive():
                        path = console.episode(body.get('session'))
                        if body.get('confirmation') != path.name: raise ValueError('删除确认不匹配')
                        if read_json(path/'session.json').get('phase') == 'recording': raise ValueError('不能删除录制中的数据')
                        trash = console.root.parent/'trash'; trash.mkdir(exist_ok=True)
                        path.rename(trash/(path.name+'_'+secrets.token_hex(4)))
                    return self.respond({'ok':True,'message':'已移入回收站，尚未释放磁盘空间'})
                if action in ('prepare','replay','stop_replay'):
                    raise ValueError('实机回放尚未验收；未发送机器人命令')
                raise ValueError('未知操作')
            except Exception as error: self.respond({'ok':False,'error':str(error)},409)
    return Handler


def serve(root, host='0.0.0.0', port=8878):
    console = Console(root)
    server = ThreadingHTTPServer((host,port),handler_for(console))
    server.daemon_threads = True
    print(json.dumps({'url':f'http://{host}:{port}', 'root':str(console.root)},ensure_ascii=False), flush=True)
    try: server.serve_forever()
    finally: server.server_close(); console.executor.shutdown(wait=True)

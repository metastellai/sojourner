"""Local-only compatibility receipts for the factory collector; no upload or robot control.

The installed factory Master requires a nonempty callback URL. This endpoint
stores original callback bytes durably; acknowledgement means metadata saved
locally, never that dataset files were copied or a cloud upload completed.
"""
from contextlib import contextmanager
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import sqlite3
import threading
import time

ROUTES={'/api/acquisition/callback/report','/api/acquisition/callback/finish'}
MAX_BODY=1024*1024

class Receipts:
    def __init__(self,root,min_free_bytes=512*1024**2):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.db=self.root/'receipts.sqlite3';self.min_free_bytes=min_free_bytes
        with self.connect() as c:
            c.execute('PRAGMA journal_mode=WAL')
            c.execute('CREATE TABLE IF NOT EXISTS receipts (id TEXT PRIMARY KEY, path TEXT NOT NULL, '
                      'peer TEXT NOT NULL, first_wall_ns INTEGER NOT NULL,last_wall_ns INTEGER NOT NULL,'
                      'duplicates INTEGER NOT NULL DEFAULT 0,body BLOB NOT NULL)')
        self.db.chmod(0o600)

    @contextmanager
    def connect(self):
        c=sqlite3.connect(str(self.db),timeout=2)
        try:
            c.execute('PRAGMA synchronous=FULL')
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise
        finally:
            c.close()

    def store(self,path,body,peer):
        if path not in ROUTES:raise ValueError('Unsupported callback route')
        if not 0<len(body)<=MAX_BODY:raise ValueError('Invalid body size')
        value=json.loads(body,parse_constant=lambda s: (_ for _ in ()).throw(ValueError('Nonfinite JSON')))
        if not isinstance(value,dict):raise ValueError('JSON object required')
        if shutil.disk_usage(self.root).free<self.min_free_bytes:
            raise OSError('Local receipt disk reserve reached; request not acknowledged')
        digest=hashlib.sha256(path.encode()+b'\0'+body).hexdigest();now=time.time_ns()
        # Commit succeeds before an HTTP success can be returned. Preserve exact input bytes.
        with self.connect() as c:
            c.execute('INSERT INTO receipts (id,path,peer,first_wall_ns,last_wall_ns,body) VALUES (?,?,?,?,?,?) '
                      'ON CONFLICT(id) DO UPDATE SET last_wall_ns=excluded.last_wall_ns,duplicates=duplicates+1',
                      (digest,path,peer,now,now,body))
        return digest

    def status(self):
        with self.connect() as c:
            rows=c.execute('SELECT path,count(*),sum(duplicates),max(last_wall_ns) FROM receipts GROUP BY path').fetchall()
            disk=c.execute('SELECT peer,body,last_wall_ns FROM receipts WHERE path=? ORDER BY last_wall_ns DESC LIMIT 128',
                           ('/api/acquisition/callback/report',)).fetchall()
        storage={}
        for peer,body,stamp in disk:
            if peer in storage:continue
            try:
                payload=json.loads(body);extra=payload.get('extend')
                extra=json.loads(extra) if isinstance(extra,str) else extra
                free=extra['freeGb']
                if extra.get('valid') is not True or isinstance(free,bool) or not isinstance(free,(int,float)) or not 0<=free<1e9:continue
                storage[peer]={'free_gib':free,'age_s':max(0,(time.time_ns()-stamp)/1e9),'path':extra.get('path')}
            except (ValueError,KeyError,TypeError):continue
        return {'mode':'local_only','remote_upload_enabled':False,'storage':storage,
                'receipt_counts':{p:{'unique':n,'repeats':repeats,'last_wall_ns':last} for p,n,repeats,last in rows},
                'dataset_files_verified':False,'scope':'local callback metadata only'}

class Server(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self,address,receipts,allowed_peers):
        self.receipts=receipts;self.allowed_peers=set(allowed_peers)
        self.slots=threading.BoundedSemaphore(8)
        super().__init__(address,Handler)
    def process_request(self,request,address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request);return
        try:super().process_request(request,address)
        except BaseException:self.slots.release();raise
    def process_request_thread(self,request,address):
        try:super().process_request_thread(request,address)
        finally:self.slots.release()

class Handler(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.0'
    def setup(self):
        super().setup();self.connection.settimeout(3)
    def log_message(self,*_):pass
    def reply(self,status,value):
        data=json.dumps(value,allow_nan=False,separators=(',',':')).encode()
        self.send_response(status);self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
    def allowed(self):
        if self.client_address[0] not in self.server.allowed_peers:
            self.reply(403,{'error':'Peer not allowed'});return False
        return True
    def do_GET(self):
        if not self.allowed():return
        if self.path!='/health':return self.reply(404,{'error':'Unknown route'})
        try:self.reply(200,self.server.receipts.status())
        except (sqlite3.Error,OSError):self.reply(503,{'error':'Local receipt storage unavailable'})
    def do_POST(self):
        if not self.allowed():return
        if self.path not in ROUTES:return self.reply(404,{'error':'Unknown callback route'})
        if self.headers.get('Transfer-Encoding'):return self.reply(400,{'error':'Content-Length required'})
        lengths=self.headers.get_all('Content-Length') or []
        if len(lengths)!=1:return self.reply(411,{'error':'One Content-Length required'})
        try:size=int(lengths[0])
        except ValueError:return self.reply(400,{'error':'Invalid Content-Length'})
        if not 0<size<=MAX_BODY:return self.reply(413,{'error':'Body limit exceeded'})
        try:
            body=self.rfile.read(size)
            if len(body)!=size:raise ValueError('Truncated callback')
            identity=self.server.receipts.store(self.path,body,self.client_address[0])
        except (ValueError,UnicodeError):return self.reply(400,{'error':'Invalid callback JSON'})
        except (OSError,sqlite3.Error):return self.reply(503,{'error':'Callback not saved locally; retry required'})
        self.reply(200,{'code':0,'message':'Callback metadata saved locally',
                        'data':{'mode':'local_only','receipt_id':identity,'remote_upload_enabled':False,
                                'dataset_files_verified':False}})

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--bind',default='192.168.11.250');p.add_argument('--port',type=int,default=18196)
    p.add_argument('--root',type=Path,required=True)
    p.add_argument('--allow-peer',action='append',default=[])
    a=p.parse_args();os.umask(0o077)
    receipts=Receipts(a.root)
    allowed=a.allow_peer or ['127.0.0.1','192.168.11.250','192.168.11.2','192.168.11.3']
    server=Server((a.bind,a.port),receipts,allowed)
    print(json.dumps({'mode':'local_only','bind':a.bind,'port':a.port,'remote_upload_enabled':False}),flush=True)
    try:server.serve_forever(poll_interval=.25)
    finally:server.server_close()

if __name__=='__main__':main()

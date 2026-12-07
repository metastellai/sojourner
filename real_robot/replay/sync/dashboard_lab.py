"""Loopback-only dashboard rehearsal. It owns a synthetic plant, never ROSA."""
import argparse
import hashlib
import json
from pathlib import Path
import secrets
import threading
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StrictBool
import uvicorn

from .fixture import Plant,reviewed,session
from .session import Feedback,Result


class Confirm(BaseModel):
    cleared: StrictBool
    estop: StrictBool
    idle: StrictBool

    class Config:
        extra = "forbid"


def application(section,dist,media_dir,key,work):
    app=FastAPI()
    lock=threading.Lock()
    live=[None,None]

    def record(event,job):
        with (work/"operator-actions.jsonl").open("a") as out:
            out.write(json.dumps({"event":event,"goal":job.goal,"at":time.time()},ensure_ascii=False)+"\n")

    def authenticate(request):
        if request.client is None or request.client.host not in {"127.0.0.1","::1"}:
            raise HTTPException(403)
        origin=request.headers.get("origin")
        if origin and origin != "http://"+request.headers.get("host",""):
            raise HTTPException(403)
        token=request.headers.get("x-cruzr-operator-key","")
        if not token or not secrets.compare_digest(token.encode(),key):
            raise HTTPException(403,"需要操作密钥")

    def progress(job,plant):
        while True:
            with lock:
                plant.now=time.monotonic_ns()
                now=plant.now
                if job.phase in {"completed","stopped","unresolved"}:
                    record(job.phase,job)
                    return
                job.feedback(now,Feedback(now,plant.measured(),True))
                job.tick(now)
                if job.phase=="cancelling":
                    job.result(now,Result(job.goal,"cancelled",False))
                if job.phase=="running" and now-plant.start >= int(plant.t[-1]*1e9):
                    job.result(now,Result(job.goal,"succeeded",True))
            time.sleep(.02)

    @app.get("/api/replay-lab/{episode}")
    def status(episode:str):
        if episode!=section.episode:
            raise HTTPException(404)
        with lock:
            return {"speed":.5,"simulated":True,
                    **(live[0].status() if live[0] else {"phase":"prepared"})}

    @app.post("/api/replay-lab/{episode}/start")
    def start(episode:str,body:Confirm,request:Request):
        authenticate(request)
        if episode!=section.episode:
            raise HTTPException(404)
        if not (body.cleared and body.estop and body.idle):
            raise HTTPException(422,"请完成全部现场确认")
        with lock:
            if live[0] and live[0].phase not in {"completed","stopped"}:
                raise HTTPException(409,"已有回放或停点待核查")
            plant=Plant()
            plant.now=time.monotonic_ns()
            job=session(section,plant)
            issued=tuple(section.targets[0])
            job.start(plant.now,Feedback(plant.now,issued,True),issued)
            live[:]=[job,plant]
            record("start",job)
            threading.Thread(target=progress,args=(job,plant),daemon=True).start()
            return job.status()

    @app.post("/api/replay-lab/{episode}/stop")
    def stop(episode:str,request:Request):
        authenticate(request)
        with lock:
            job,plant=live
            if episode!=section.episode or job is None:
                raise HTTPException(404)
            plant.now=time.monotonic_ns()
            job.stop(plant.now)
            record("stop_requested",job)
            return job.status()

    @app.get("/api/episodes/{episode}")
    def detail(episode:str):
        if episode!=section.episode:
            raise HTTPException(404)
        return json.loads((media_dir/"detail.json").read_bytes())

    @app.get("/api/episodes/{episode}/curves")
    def curves(episode:str,topic:str):
        return {"topic":topic,"aligned":True,"series":{}}

    @app.get("/api/episodes")
    @app.get("/api/jobs")
    def empty():
        return []

    if (media_dir/"media").is_dir():
        app.mount("/fixture-media",StaticFiles(directory=media_dir/"media"))
    app.mount("/",StaticFiles(directory=dist,html=True))
    return app


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("preview","archive","dist","fixtures","keyfile","work"):
        p.add_argument(name,type=Path)
    p.add_argument("--preview-sha",required=True)
    p.add_argument("--port",type=int,default=19224)
    a=p.parse_args()
    if hashlib.sha256(a.preview.read_bytes()).hexdigest()!=a.preview_sha:
        p.error("reviewed preview digest mismatch")
    key=a.keyfile.read_bytes().strip()
    if len(key)<16:
        p.error("local rehearsal key required")
    app=application(reviewed(a.preview,a.archive),a.dist,a.fixtures,key,a.work)
    uvicorn.run(app,host="127.0.0.1",port=a.port)


if __name__=="__main__":
    main()

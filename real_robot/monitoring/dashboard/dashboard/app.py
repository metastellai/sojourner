"""Operator dashboard with local-only offline jobs and no robot write API."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict

from . import bags, media
from .live import LiveCache, snapshot
from .controls import ACTIONS, Controls, Rejected, client_allowed
from .operator_status import board_status, pico_status
from .preview_cache import PreviewCache
from .replay_live import EPISODES as REPLAY_EPISODES, Replay

ROOT=Path(os.environ.get("CRUZR_EPISODES",Path.home()/"zihan/data/cruzr_pico/episodes")).resolve()
STATE=Path(os.environ.get("CRUZR_DASHBOARD_STATE",Path.home()/".local/share/cruzr-dashboard")).resolve()
DIST=Path(os.environ.get("CRUZR_DASHBOARD_DIST",Path(__file__).resolve().parents[1]/"dist"))
if STATE.is_relative_to(ROOT):
    raise RuntimeError("Dashboard state must be outside the recording root")
ID=re.compile(r"teleop_\d{8}_\d{6}_[a-f0-9]{8}")
APP=FastAPI(title="CRUZR 数据工作台", docs_url=None, redoc_url=None)
LIVE=LiveCache()
TOOLS=LiveCache()
PREVIEWS=PreviewCache()
POOL=ThreadPoolExecutor(max_workers=1,thread_name_prefix="offline-job")
LOCK=threading.Lock()
ACTIVE=None
CACHE=STATE/"cache"
JOBS=STATE/"jobs"
EXPORT=STATE/"exports"
for path in (CACHE,JOBS,EXPORT):
    path.mkdir(parents=True,exist_ok=True)
    if path.resolve().is_relative_to(ROOT):
        raise RuntimeError("Dashboard output resolves inside recordings")
CONTROL=Controls(STATE,ROOT)
REPLAY=Replay(STATE,ROOT,CONTROL)


class Confirmation(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    cleared: bool
    estop_attended: bool


def ensure_local_post(request):
    origin=request.headers.get("origin")
    if origin and (urlsplit(origin).scheme not in ("http","https") or urlsplit(origin).netloc!=request.headers.get("host")):
        raise HTTPException(403,"跨站作业请求被拒绝")
    if request.headers.get("sec-fetch-site") in ("cross-site","same-site"):
        raise HTTPException(403,"跨站作业请求被拒绝")


def session(name):
    if not ID.fullmatch(name):
        raise HTTPException(404,"录制不存在")
    path=ROOT/name
    if path.is_symlink() or not path.is_dir():
        raise HTTPException(404,"录制不存在")
    if (path/"session.json").is_symlink():
        raise HTTPException(404,"会话清单不在录制目录")
    meta=bags.read_json(path/"session.json",{})
    if not meta or meta.get("phase") not in {"finished","writer_failed"}:
        raise HTTPException(404,"该段尚未保存")
    return path,meta


def export_blockers(meta):
    checks = {
        "采样未完整保存":meta.get("phase")!="finished" or bool(meta.get("writer_error")),
        "仅诊断或没有确认结束":meta.get("validation_only") or not meta.get("demonstration_complete"),
        "原始相机限频":meta.get("camera_max_hz")!=0,
        "时钟未核验":meta.get("clock_quality",{}).get("verified") is not True,
        "录制缺流、写入丢包或源重连":bool(meta.get("missing_expected_topics")) or bool(meta.get("native_reconnects"))
            or any(meta.get("queue_dropped_messages",{}).values()) or meta.get("data_complete") is False,
    }
    return [text for text,failed in checks.items() if failed]


def listing(path,meta):
    start=meta.get("started_wall_ns")
    end=meta.get("stop_requested_wall_ns") or meta.get("finished_wall_ns")
    length=max(0,(end-start)/1e9) if start and end else None
    return {"id":path.name,"start_ns":start,"duration":length,"task":meta.get("task") or "",
            "phase":meta.get("phase"),"complete":meta.get("data_complete"),"verified":meta.get("clock_quality",{}).get("verified"),
            "jump_count":meta.get("clock_quality",{}).get("jump_count"),"reconnects":meta.get("native_reconnects"),
            "missing":meta.get("missing_expected_topics",[]),"drops":meta.get("queue_dropped_messages",{}),
            "validation":bool(meta.get("validation_only")),"blockers":export_blockers(meta),
            "camera_coverage":{key:meta.get("topics",{}).get(topic,{}).get("count",0)
                               for key,topic in bags.CAMERA_TOPICS.items()},
            "existing_export":bags.read_json(path/"lerobot_export_v5.json",{}).get("state"),
            "admission":bags.read_json(path/"upper22_admission.json",{}).get("state")}


def atomic(path,data):
    scratch=path.with_suffix(".tmp")
    scratch.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False))
    scratch.replace(path)


def offline(job,path,revision,kind,camera):
    global ACTIVE
    record=JOBS/f"{job}.json"
    initial=bags.read_json(record,{})
    atomic(record,{**initial,"state":"running"})
    try:
        if bags.version(path)!=revision:
            raise ValueError("原始录制版本已变化")
        if kind=="media":
            output=media.encode(path,camera,CACHE)
            result={"file":output.name}
        else:
            output=EXPORT/path.name/job
            env=dict(os.environ)
            env["PYTHONPATH"]=os.environ["CRUZR_RECORDER_SOURCE"]
            for key in ("HF_HUB_OFFLINE","HF_DATASETS_OFFLINE","OMP_NUM_THREADS","MKL_NUM_THREADS","OPENBLAS_NUM_THREADS"):
                env[key]="1"
            output.parent.mkdir(parents=True,exist_ok=True)
            with (JOBS/f"{job}.log").open("wb") as log:
                proc=subprocess.run([sys.executable,"-B",str(Path(__file__).with_name("export_worker.py")),str(path),str(output)],
                                    env=env,stdout=log,stderr=log,timeout=1800)
            if proc.returncode:
                log_path=JOBS/f"{job}.log"
                with log_path.open("rb") as log:
                    log.seek(max(0,log_path.stat().st_size-4000))
                    lines=log.read().decode(errors="replace").splitlines()
                raise ValueError(lines[-1][:320] if lines else "导出器失败")
            report=bags.read_json(output/"export_manifest.json",{})
            result={"output":str(output.relative_to(STATE)),"frames":report.get("frames"),
                    "training_ready":report.get("training_ready"),"report_url":f"/api/jobs/{job}/report"}
        if bags.version(path)!=revision:
            raise ValueError("处理期间原始录制版本已变化")
        atomic(record,{**initial,"state":"finished",**result})
    except Exception as error:
        atomic(record,{**initial,"state":"failed","error":str(error)[:350]})
    finally:
        with LOCK:
            ACTIVE=None


def submit(path,kind,camera=None):
    global ACTIVE
    revision=bags.version(path)
    job=hashlib.sha256(repr((kind,path.name,revision,camera)).encode()).hexdigest()[:22]
    with LOCK:
        existing=bags.read_json(JOBS/f"{job}.json",{})
        if existing.get("state")=="finished" and (kind!="media" or (CACHE/existing["file"]).is_file()):
            return existing
        if ACTIVE==job:
            return existing
        if ACTIVE is not None:
            raise HTTPException(409,"已有后台作业，请等待完成")
        if shutil.disk_usage(STATE).free<5*1024**3:
            raise HTTPException(507,"工作台所在磁盘剩余不足 5 GiB")
        # Preserve the newest generated previews and reclaim only our own cache.
        files=sorted(CACHE.glob("*.mp4"),key=lambda p:p.stat().st_mtime,reverse=True)
        total=0
        for file in files:
            total+=file.stat().st_size
            if total>4*1024**3:
                file.unlink()
        ACTIVE=job
        queued={"id":job,"episode":path.name,"kind":kind,"camera":camera,"state":"queued","created":time.time()}
        atomic(JOBS/f"{job}.json",queued)
        POOL.submit(offline,job,path,revision,kind,camera)
    return queued


@APP.get("/api/status")
def status():
    return snapshot(ROOT,LIVE,PREVIEWS.refresh())


@APP.get("/api/tools")
def tool_status(request:Request):
    inputs=TOOLS.refresh((("pico",pico_status,8),("motion",lambda:board_status("motion"),14),
                          ("vision",lambda:board_status("vision"),14)))
    return {"inputs":inputs,"actions":ACTIONS,"records":CONTROL.records(),
            "active":CONTROL.active is not None,
            "control_network":client_allowed(request.client.host if request.client else "")}


@APP.post("/api/actions/{action}",status_code=202)
def confirm_action(action:str,confirmation:Confirmation,request:Request):
    ensure_local_post(request)
    if action not in ACTIONS:
        raise HTTPException(404,"未知操作")
    if request.query_params:
        raise HTTPException(422,"此操作不接受额外参数")
    if not confirmation.cleared or not confirmation.estop_attended:
        raise HTTPException(422,"请分别确认周围已清空且有人守急停")
    host=request.client.host if request.client else ""
    if not CONTROL.authorized(request.headers.get("x-cruzr-operator-key"),host):
        raise HTTPException(403,"需要通过 Tailscale 或本机连接，并提供操作密钥")
    try:
        return CONTROL.submit(action,host)
    except Rejected as error:
        raise HTTPException(409,str(error)) from error


class ReplayConfirmation(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    cleared: bool
    estop: bool
    idle: bool


def replay_key(request):
    ensure_local_post(request)
    if request.query_params:
        raise HTTPException(422,"不接受额外参数")
    host=request.client.host if request.client else ""
    if not CONTROL.authorized(request.headers.get("x-cruzr-operator-key"),host):
        raise HTTPException(403,"需要操作密钥")


@APP.get("/api/robot-replay/{episode}")
def replay_status(episode:str):
    if episode not in REPLAY_EPISODES:
        raise HTTPException(404,"此录制没有核准的回放候选")
    return REPLAY.status(episode)


@APP.post("/api/robot-replay/{episode}/start",status_code=202)
def replay_start(episode:str,confirmation:ReplayConfirmation,request:Request):
    if not (confirmation.cleared and confirmation.estop and confirmation.idle):
        raise HTTPException(422,"请完成三项现场确认")
    replay_key(request)
    if episode not in REPLAY_EPISODES:
        raise HTTPException(404,"此录制没有核准的回放候选")
    try:
        REPLAY.start(episode)
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from exc
    return {"phase":"prechecking"}


@APP.post("/api/robot-replay/{episode}/stop",status_code=202)
def replay_stop(episode:str,request:Request):
    replay_key(request)
    if episode not in REPLAY_EPISODES:
        raise HTTPException(404,"回放会话不存在")
    REPLAY.stop(episode)
    return {"phase":"cancelling"}


@APP.get("/api/live/{camera}.jpg")
def live_frame(request:Request,camera:str):
    frame=PREVIEWS.get(camera)
    if frame is None:
        raise HTTPException(404,"无预览",headers={"Cache-Control":"no-store"})
    tag=f'"{frame.version}"'
    headers={"Cache-Control":"private, no-cache","ETag":tag}
    if request.headers.get("if-none-match")==tag:
        return Response(status_code=304,headers=headers)
    return Response(frame.data,media_type="image/jpeg",headers=headers)


@APP.get("/api/episodes")
def episodes():
    result=[]
    for path in sorted(ROOT.glob("teleop_*"),reverse=True):
        try:
            item,meta=session(path.name)
            result.append(listing(item,meta))
        except HTTPException:
            pass
    return result


@APP.get("/api/episodes/{name}")
def details(name:str):
    path,meta=session(name)
    try:
        _,streams,zero,verified,unaligned,notes,counts=bags.index(path,bags.version(path))
        topics={}
        for topic,rows in streams.items():
            if rows:
                topics[topic]={"count":counts[topic],"aligned":verified and topic not in unaligned,
                               "indexed":True,"duration":(rows[-1].pos-zero[topic])/1e9,
                               **bags.quality(rows,zero[topic])}
        for topic,stats in meta.get("topics",{}).items():
            if topic not in topics and isinstance(stats,dict):
                topics[topic]={"count":stats.get("count"),"hz":None,"indexed":False,"aligned":False,
                               "gaps":[],"gap_count":None,"duration":0}
        return {**listing(path,meta),"topics":topics,"notes":notes,
                "timeline":"clock-qualified_receive" if verified else "independent",
                "clock_events":meta.get("clock_quality",{}).get("events",[]),
                "media":[media.camera_view(path,c,CACHE) for c in bags.CAMERAS]}
    except (ValueError,KeyError,OSError) as error:
        raise HTTPException(422,"录制索引不可用："+str(error)[:160]) from error


@APP.get("/api/episodes/{name}/curves")
def curves(name:str,topic:str, start:float=Query(ge=0), end:float=Query(gt=0,le=86400), pixels:int=Query(400,ge=60,le=1200)):
    if topic not in bags.CURVES or end<=start:
        raise HTTPException(422,"无效话题或时间窗")
    path,_=session(name)
    try:
        return bags.series(path,topic,start,end,pixels)
    except (ValueError,KeyError,TypeError) as error:
        raise HTTPException(422,"曲线不可用："+str(error)[:160]) from error


@APP.get("/api/episodes/{name}/media/{camera}/{variant}")
def video(name:str,camera:str,variant:str):
    path,_=session(name)
    if camera not in bags.CAMERAS:
        raise HTTPException(404)
    if variant=="export.mp4":
        _,origin,linked=media.camera_index(path,camera,bags.version(path))
        file,_=media.exported(path,camera,origin) if linked else (None,None)
    elif variant=="cache.mp4":
        file=CACHE/f"{media.key_for(path,camera)}.mp4"
    else:
        raise HTTPException(404)
    if file is None or not file.is_file():
        raise HTTPException(404,"没有可回看的视频")
    return FileResponse(file,media_type="video/mp4")


@APP.get("/api/episodes/{name}/media/{camera}/frame/{stamp}.jpg")
def image(name:str,camera:str,stamp:str):
    path,_=session(name)
    if camera not in bags.CAMERAS or not re.fullmatch(r"[0-9]{15,21}",stamp):
        raise HTTPException(404)
    try:
        file=bags.containment(path,path/"preview"/camera/f"{stamp}.jpg")
    except FileNotFoundError as error:
        raise HTTPException(404) from error
    return FileResponse(file,media_type="image/jpeg")


@APP.post("/api/episodes/{name}/media/{camera}",status_code=202)
def build_media(request:Request,name:str,camera:str):
    ensure_local_post(request)
    if camera not in bags.CAMERAS:
        raise HTTPException(404)
    return submit(session(name)[0],"media",camera)


@APP.post("/api/episodes/{name}/export",status_code=202)
def build_export(request:Request,name:str):
    ensure_local_post(request)
    path,meta=session(name)
    blockers=export_blockers(meta)
    if blockers:
        raise HTTPException(409,"、".join(blockers))
    return submit(path,"export")


def show_job(job):
    if not re.fullmatch(r"[a-f0-9]{22}",job):
        raise HTTPException(404)
    result=bags.read_json(JOBS/f"{job}.json")
    if result is None:
        raise HTTPException(404)
    if result["state"] in ("queued","running") and job!=ACTIVE:
        return {**result,"state":"interrupted","error":"服务已重启，请重新提交"}
    return result


@APP.get("/api/jobs")
def jobs():
    return [show_job(p.stem) for p in sorted(JOBS.glob("*.json"),key=lambda p:p.stat().st_mtime,reverse=True)[:50]]


@APP.get("/api/jobs/{job}")
def job_status(job:str):
    return show_job(job)


@APP.get("/api/jobs/{job}/report")
def export_report(job:str):
    value=show_job(job)
    if value.get("kind")!="export" or value["state"]!="finished":
        raise HTTPException(404)
    path=(STATE/value["output"]/"export_manifest.json").resolve()
    if not path.is_relative_to(EXPORT) or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path,media_type="application/json")


APP.mount("/",StaticFiles(directory=DIST,html=True),name="dashboard")

"""Map offline media to recorded clocks and build a display cache on demand."""
from bisect import bisect_left
from fractions import Fraction
from functools import lru_cache
import hashlib
from pathlib import Path
import tempfile

from .bags import CAMERA_TOPICS, containment, index, quality, read_json, samples, version


def exported(episode, camera, origin):
    name = {"wrist_left":"left_wrist","wrist_right":"right_wrist","stereo":"head"}[camera]
    release=episode/"derived/training_10hz_v5"
    report=read_json(release/"export_manifest.json",{})
    if not report or not (episode/"session.json").is_file():
        return None,None
    if report.get("source_session_sha256")!=hashlib.sha256((episode/"session.json").read_bytes()).hexdigest():
        return None,None
    files=list((release/"lerobot_v3/videos"/f"observation.images.{name}").glob("chunk-*/*.mp4"))
    timing=report.get("action_timeline",{})
    segments=report.get("segments",[])
    fps=timing.get("fps")
    if len(files)!=1 or fps!=10 or not segments:
        return None,None
    if not files[0].resolve().is_relative_to(episode):
        return None,None
    mapping=[]
    position=0.0
    for seg in segments:
        start,end=seg["source_interval_ns"]
        if end<start or seg["frames"]<1:
            return None,None
        span=seg["frames"]/fps
        mapping.append([(start-origin)/1e9, (end-origin)/1e9, position, span])
        position+=span
    return containment(episode,files[0]),mapping


def jpeg_index(episode,camera,rows,zero):
    lookup=sorted((s.wall,s.pos) for s in rows)
    walls=[x[0] for x in lookup]
    frames=[]
    for path in sorted((episode/"preview"/camera).glob("*.jpg")):
        if not path.stem.isdigit() or not walls:
            continue
        stamp=int(path.stem)
        i=bisect_left(walls,stamp)
        candidates=lookup[max(0,i-1):i+1]
        wall,pos=min(candidates,key=lambda item:abs(item[0]-stamp))
        if abs(wall-stamp)<=250_000_000:
            frames.append([(pos-zero)/1e9,path.stem])
    return sorted(frames)


def key_for(episode,camera):
    return hashlib.sha256(repr((episode.name,camera,version(episode))).encode()).hexdigest()[:22]


@lru_cache(maxsize=12)
def camera_index(episode,camera,revision):
    meta, streams, clocks, verified, unaligned, _, _=index(episode,revision)
    topic=CAMERA_TOPICS[camera]
    rows=streams.get(topic,[])
    origin=clocks.get(topic,0)
    return rows,origin,verified and topic not in unaligned


def camera_view(episode,camera,cache):
    rows,origin,linked=camera_index(episode,camera,version(episode))
    common={"camera":camera,"linked":linked,"source":None,"frames":[],"gaps":quality(rows,origin)["gaps"]}
    if not rows:
        return common
    base=f"/api/episodes/{episode.name}/media/{camera}"
    if linked:
        file,segments=exported(episode,camera,origin)
        if file:
            return {**common,"source":"export","url":f"{base}/export.mp4","segments":segments}
    target=cache/f"{key_for(episode,camera)}.mp4"
    begin=(rows[0].pos-origin)/1e9
    if target.is_file():
        return {**common,"source":"cache","url":f"{base}/cache.mp4",
                "segments":[[begin,(rows[-1].pos-origin)/1e9,0,(rows[-1].pos-rows[0].pos)/1e9]]}
    frames=jpeg_index(episode,camera,rows,origin)
    return {**common,"source":"preview" if frames else None,"frames":frames[:12000],
            "frame_base":f"{base}/frame/","can_build":True,"duration":(rows[-1].pos-origin)/1e9}


def encode(episode,camera,cache):
    import av
    from PIL import Image
    from cruzr_pico.lerobot_export import rgb_image
    rev=version(episode)
    rows,_,_=camera_index(episode,camera,rev)
    if not rows:
        raise ValueError("该相机没有原始帧")
    if len(rows)>18_000:
        raise ValueError("该段相机超过 18000 帧，请使用原始包或既有导出")
    destination=cache/f"{key_for(episode,camera)}.mp4"
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        scratch=Path(tmp)/"preview.mp4"
        with av.open(str(scratch),mode="w",options={"movflags":"+faststart"}) as output:
            track=output.add_stream("libx264",rate=30,options={
                "preset":"ultrafast","tune":"zerolatency","crf":"24","threads":"1"})
            track.width,track.height,track.pix_fmt=640,360,"yuv420p"
            track.codec_context.thread_count=1
            track.time_base=track.codec_context.time_base=Fraction(1,1000)
            previous=-1
            for sample,msg in samples(episode,rows):
                pts=(sample.pos-rows[0].pos)//1_000_000
                if pts<=previous:
                    continue
                image=Image.fromarray(rgb_image(msg))
                image.thumbnail((640,360))
                canvas=Image.new("RGB",(640,360))
                canvas.paste(image,((640-image.width)//2,(360-image.height)//2))
                frame=av.VideoFrame.from_image(canvas)
                frame.pts,frame.time_base=pts,Fraction(1,1000)
                for packet in track.encode(frame):
                    output.mux(packet)
                previous=pts
            for packet in track.encode():
                output.mux(packet)
        if version(episode)!=rev:
            raise ValueError("录制源已变化")
        scratch.replace(destination)
    return destination

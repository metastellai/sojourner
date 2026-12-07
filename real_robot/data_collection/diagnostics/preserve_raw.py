"""Preserve completed diagnostic raw recordings by hard link; never capture/control.

The ten-session working cache may rotate. Archived completed sessions are never
pruned. Active sessions are left to the existing writer and archived on finish.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import time

SCHEMA='cruzr_teleop_blackbox_v1'

def atomic(path,value):
    temp=path.with_name(path.name+'.pending')
    with temp.open('w')as stream:
        json.dump(value,stream,indent=2);stream.flush();os.fsync(stream.fileno())
    temp.replace(path)

def preserve(source,archive):
    source,archive=Path(source),Path(archive)
    if source.is_symlink() or not source.is_dir():raise ValueError('Owned regular source directory required')
    meta_raw=(source/'session.json').read_bytes();meta=json.loads(meta_raw)
    if meta.get('schema')!=SCHEMA or meta.get('session')!=source.name:raise ValueError('Recorder identity mismatch')
    if meta.get('phase')!='finished' or not meta.get('finished_wall_ns'):return None
    archive.mkdir(parents=True,exist_ok=True)
    if source.stat().st_dev!=archive.stat().st_dev:raise ValueError('Archive must share source filesystem for zero-copy preservation')
    destination=archive/source.name
    if destination.is_symlink():raise ValueError('Archive destination cannot be a symlink')
    destination.mkdir(exist_ok=True)
    marker=destination/'raw_preservation_manifest.json'
    if marker.exists():
        old=json.loads(marker.read_text())
        if old.get('source_session_sha256')!=hashlib.sha256(meta_raw).hexdigest():raise ValueError('Completed source metadata changed; archive not overwritten')
        return old
    files=[]
    for path in sorted(source.rglob('*')):
        info=path.lstat()
        if stat.S_ISDIR(info.st_mode):continue
        if not stat.S_ISREG(info.st_mode):raise ValueError('Nonregular source member: '+str(path))
        relative=path.relative_to(source);target=destination/relative
        target.parent.mkdir(parents=True,exist_ok=True)
        if target.exists():
            if not os.path.samefile(path,target):raise ValueError('Existing archive member differs; never overwrite')
        else:os.link(path,target)
        after=target.stat()
        if (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns)!=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns):raise ValueError('Source changed during preservation')
        files.append({'path':str(relative),'bytes':after.st_size,'mtime_ns':after.st_mtime_ns,'device':after.st_dev,'inode':after.st_ino})
    if (source/'session.json').read_bytes()!=meta_raw:raise ValueError('Session changed during preservation')
    result={'schema':'cruzr_raw_preservation_v1','complete':True,'source':str(source),'session':source.name,
            'source_session_sha256':hashlib.sha256(meta_raw).hexdigest(),'source_phase':meta['phase'],
            'method':'same-filesystem hard links; original bytes/timestamps, no resampling',
            'raw_identity_verification':'same device/inode/size/mtime; raw payloads not reserialized',
            'independent_media_backup':False,'recording_completeness_claimed':False,
            'files':files,'bytes':sum(f['bytes']for f in files),'archived_wall_ns':time.time_ns()}
    atomic(marker,result);return result

def scan(root,archive):
    result={'archived':[],'active':[],'errors':{}}
    for source in sorted(Path(root).glob('teleop_*')):
        try:
            item=preserve(source,archive)
            if item:result['archived'].append({'session':source.name,'files':len(item['files']),'bytes':item['bytes']})
            else:result['active'].append(source.name)
        except (OSError,ValueError,KeyError)as error:result['errors'][source.name]=str(error)
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path('/home/ubuntu/miaoyi/data/teleop_blackbox'))
    p.add_argument('--archive',type=Path,default=Path('/home/ubuntu/miaoyi/data/teleop_raw_archive'))
    p.add_argument('--once',action='store_true');a=p.parse_args()
    a.archive.mkdir(parents=True,exist_ok=True)
    import fcntl
    with(a.archive/'.preservation.lock').open('a')as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        while True:
            result=scan(a.root,a.archive);result.update(updated_wall_ns=time.time_ns(),pid=os.getpid(),source=str(a.root),archive=str(a.archive),source_cache_may_rotate=True,archived_data_auto_delete=False)
            atomic(a.archive/'preservation_status.json',result)
            if a.once:print(json.dumps(result));return
            time.sleep(1)
if __name__=='__main__':main()

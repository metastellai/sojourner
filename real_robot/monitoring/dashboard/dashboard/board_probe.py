"""Runs read-only on a board. Invoked by fixed SSH command; never changes Docker."""
from datetime import datetime
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path("/etc/walker/log/motion")
FILE = re.compile(r"ecmaster\.(\d{8}-\d{6})\.(\d+)\.log")
STATE = re.compile(rb"(?:UbtServo |slave )<?(\d+)>?.*(?: -> |change ecat state:\s*)([A-Z][A-Z0-9_-]*)\b")
MASTER = re.compile(rb"\bmaster state (?:changed .* to <|is\s+)([A-Z][A-Z0-9_-]*)\b", re.IGNORECASE)
ALERT = re.compile(
    rb"Not all EtherCAT slave devices in operational state|"
    rb"EC_NOTIFY_(?:CYCCMD_WKC_ERROR|FRAME_RESPONSE_ERROR|SLAVE_NOT_ADDRESSABLE)|"
    rb"\b(?:lost|missing|dropped|missed) (?:EtherCAT )?frames?\b|"
    rb"\b(?:EtherCAT )?frames?\s+(?:is\s+|was\s+)?(?:lost|missing|dropped|missed|loss)\b|"
    rb"\b(?:wkc|working counter)\s+(?:error|mismatch|wrong)\b|"
    rb"\b(?:slave|link)\b.{0,80}\b(?:lost|disconnected)\b",
    re.IGNORECASE,
)
EXPECTED_STATIONS = 27


def rows():
    ids=subprocess.check_output(["docker","ps","-aq","--filter","label=com.docker.compose.project=walker"],text=True,timeout=3).split()
    template='{{json .Name}} {{json .Config.Image}} {{json .State.Status}} {{json .State.StartedAt}} {{json .RestartCount}}'
    output=subprocess.check_output(["docker","inspect","--format",template,*ids],text=True,timeout=4) if ids else ""
    parser=json.JSONDecoder()
    result=[]
    for line in output.splitlines():
        values=[]
        while line:
            item,offset=parser.raw_decode(line)
            values.append(item)
            line=line[offset:].lstrip()
        name, image, state, stamp, restarts=values
        result.append({"name":name.removeprefix("/"),"image":image,"state":state,"started":stamp,"restarts":restarts})
    return sorted(result,key=lambda v:v["name"])


def ethercat(hw_started, root=ROOT):
    unknown={"all_op":None,"observed":0}
    if hw_started is None:
        return unknown
    groups={}
    for path in root.glob("ecmaster.*.*.log"):
        name=FILE.fullmatch(path.name)
        if name:
            prefix,segment=name.groups()
            groups.setdefault(prefix,[]).append((int(segment),path))
    if not groups:
        return unknown
    prefix=max(groups)
    segments=sorted(groups[prefix])
    # Link the log session to the current hw container, even when routine logs
    # are quiet. Never infer health from an older container's OP transitions.
    if datetime.strptime(prefix,"%Y%m%d-%H%M%S").timestamp()<int(hw_started):
        return {**unknown,"log_session":prefix}
    if any(segment!=index for index,(segment,_) in enumerate(segments)):
        return {**unknown,"log_session":prefix,"incomplete":True}
    states={}
    main=None
    reached_op=False
    alert=None
    op=0
    for index,path in segments:
        with path.open("rb") as src:
            for lineno,line in enumerate(src,1):
                m=MASTER.search(line)
                if m:
                    main=m[1].upper()
                s=STATE.search(line)
                if s:
                    device=int(s[1])
                    op+=int(s[2]==b"OP")-int(states.get(device)==b"OP")
                    states[device]=s[2]
                if reached_op and (m and main!=b"OP" or s and s[2]!=b"OP"
                                   or ALERT.search(line) and b"[ENABLED]" not in line):
                    alert=f"{path.name}:{lineno}"
                if main==b"OP" and len(states)==op==EXPECTED_STATIONS:
                    reached_op=True
    observed=len(states)
    if (root / f"ecmaster.{prefix}.{segments[-1][0]+1}.log").exists():
        return {**unknown,"log_session":prefix,"incomplete":True}
    failed=alert is not None or main not in (None,b"OP") or op<observed
    return {"all_op":False if failed else (True if reached_op and observed==EXPECTED_STATIONS else None),
            "observed":observed,"in_op":op,"log_session":prefix,"segments":len(segments),"alert":alert}


if __name__=="__main__":
    board=sys.argv[1]
    inventory=rows()
    hw=next((item for item in inventory if item["name"]=="walker-motion.hw-1" and item["state"]=="running"),None)
    # Docker reports RFC3339Nano UTC. Motion's Python also supports pre-3.11.
    started=datetime.fromisoformat(hw["started"][:19]+"+00:00").timestamp() if hw else None
    print(json.dumps({"rows":inventory,"ethercat":ethercat(started) if board=="motion" else None}))

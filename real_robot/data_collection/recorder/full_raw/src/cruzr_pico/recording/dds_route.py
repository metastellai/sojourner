"""Bind the recorder DDS reader to the robot LAN address active at startup."""
import atexit
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import subprocess
import tempfile
import xml.etree.ElementTree as ET


def render_profile(template, routes):
    addresses={(r["dev"], IPv4Address(r["prefsrc"])) for r in routes}
    if len(addresses)!=1:
        raise RuntimeError("motion and vision must share one robot LAN route")
    _, address=addresses.pop()
    if address.is_loopback or address.is_unspecified:
        raise RuntimeError("robot LAN source is invalid")
    node=ET.fromstring(template)
    interfaces=node.findall(".//{*}interfaceWhiteList/{*}address")
    if len(interfaces)!=1:
        raise RuntimeError("recording DDS template must have one interface address")
    interfaces[0].text=str(address)
    ET.register_namespace("",node.tag.split("}")[0].removeprefix("{"))
    return ET.tostring(node,encoding="unicode")


def configure_live_profile():
    if os.environ.get("RMW_IMPLEMENTATION","rmw_fastrtps_cpp")!="rmw_fastrtps_cpp":
        return
    template=Path(__file__).with_name("robot_dds.xml")
    routes=[json.loads(subprocess.check_output(["ip","-j","route","get",host],text=True,timeout=2))[0]
            for host in ("192.168.11.2","192.168.11.3")]
    profile=render_profile(template.read_text(),routes)
    fd,path=tempfile.mkstemp(prefix="cruzr-recorder-dds-",suffix=".xml")
    with os.fdopen(fd,"w") as stream:
        stream.write(profile)
    atexit.register(Path(path).unlink,missing_ok=True)
    os.environ["FASTRTPS_DEFAULT_PROFILES_FILE"]=path

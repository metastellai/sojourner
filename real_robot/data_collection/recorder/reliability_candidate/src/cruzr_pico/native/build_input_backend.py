"""Add a reviewed Python runtime guard to a separate factory input-backend copy.

Run with Python 3.10 on the P6000. Original executable, PYZ modules and .so files
remain unchanged. The added hook runs before the factory main entry point.
"""
import hashlib,json,marshal,struct,sys,zlib
from pathlib import Path
FACTORY_SHA='e88b83b7936a13f5fb71b99416e0d6bcc844b9361524ef709f87fd04ed449d16'
MAGIC=b'MEI\014\013\012\013\016'
def read_archive(raw):
 index=raw.rfind(MAGIC);assert index>=0
 cookie=struct.unpack('!8sIIII64s',raw[index:index+88]);base=index+88-cookie[1];toc=raw[base+cookie[2]:base+cookie[2]+cookie[3]];pos=0;entries=[]
 while pos<len(toc):
  size,off,packed,plain,compressed,kind=struct.unpack('!iIIIBB',toc[pos:pos+18]);name=toc[pos+18:pos+size].split(b'\0',1)[0].decode();entries.append({'name':name,'data':raw[base+off:base+off+packed],'plain':plain,'compressed':compressed,'kind':kind});pos+=size
 return raw[:base],cookie,entries

def build(factory,output,root):
 assert sys.version_info[:2]==(3,10),'Compile the hook with the factory Python version'
 raw=Path(factory).read_bytes();assert hashlib.sha256(raw).hexdigest()==FACTORY_SHA,'Factory input backend identity changed'
 prefix,cookie,entries=read_archive(raw);assert cookie[4]==310
 root=Path(root);expected={n:hashlib.sha256((root/n).read_bytes()).hexdigest() for n in ['backend_input_guard.py','input_lease.py']}
 hook=f'''import importlib.util,json,os,sys,hashlib
from pathlib import Path
root=Path({str(root)!r});expected={expected!r}
for name,digest in expected.items():
 if hashlib.sha256((root/name).read_bytes()).hexdigest()!=digest:raise RuntimeError('SDK input guard source identity changed: '+name)
spec=importlib.util.spec_from_file_location('_cruzr_backend_input_guard',root/'backend_input_guard.py');guard=importlib.util.module_from_spec(spec);spec.loader.exec_module(guard)
result=guard.install(root,expected)
if os.environ.get('CRUZR_INPUT_GUARD_SELF_TEST')=='1':
 result['factory_behavior_test']=guard.self_test_factory_behavior()
 print(json.dumps(result));sys.stdout.flush();os._exit(0)
'''
 data=marshal.dumps(compile(hook,'cruzr_sdk_input_guard_hook.py','exec'));entry={'name':'pyi_rth_cruzr_sdk_input_guard','data':zlib.compress(data),'plain':len(data),'compressed':1,'kind':ord('s')}
 at=next(i for i,e in enumerate(entries) if e['name']=='main' and e['kind']==ord('s'));entries.insert(at,entry)
 payload=bytearray();toc=bytearray()
 for e in entries:
  offset=len(payload);payload.extend(e['data']);name=e['name'].encode()+b'\0';size=(18+len(name)+15)//16*16
  toc.extend(struct.pack('!iIIIBB',size,offset,len(e['data']),e['plain'],e['compressed'],e['kind'])+name+b'\0'*(size-18-len(name)))
 toc_offset=len(payload);payload.extend(toc);payload.extend(struct.pack('!8sIIII64s',MAGIC,len(payload)+88,toc_offset,len(toc),cookie[4],cookie[5]));result=prefix+payload
 Path(output).write_bytes(result);Path(output).chmod(0o755)
 _,_,check=read_archive(result);by_name={e['name']:e for e in check}
 for e in entries:
  assert by_name[e['name']]['data']==e['data']
 report={'factory_executable_sha256':FACTORY_SHA,'guarded_executable_sha256':hashlib.sha256(result).hexdigest(),'original_archive_entries_unchanged':len(entries)-1,'added_entry':entry['name'],'guard_sources':expected,'guard_root':str(root),'original_factory_file_modified':False,'shared_libraries_modified':False}
 Path(str(output)+'.identity.json').write_text(json.dumps(report,indent=2)+'\n');return report
if __name__=='__main__':print(json.dumps(build(*sys.argv[1:])))

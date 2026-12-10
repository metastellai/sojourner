"""Replace the user UI gate with factory-only SDK readiness; preserve its verified WebRTC fixes."""
from pathlib import Path
import hashlib,json,struct,sys
source,output=sys.argv[1:];raw=Path(source).read_bytes();_,h,_,j=struct.unpack('<4I',raw[:16]);tree=json.loads(raw[16:16+j]);base=8+h;items=[];root=Path(__file__).parent
assert hashlib.sha256(raw).hexdigest()=='7f2d94cb948db6d6c834f3c83e203e8ec88d55bd0f64d98a5dbc50b12e3c23a2'
def walk(n,path=''):
 for name,e in n.get('files',{}).items():
  key=path+name
  if 'files' in e:walk(e,key+'/')
  elif 'offset'in e and not e.get('unpacked'):items.append((key,e))
walk(tree);data=[];offset=0;changed=[]
for name,e in sorted(items,key=lambda v:int(v[1]['offset'])):
 body=raw[base+int(e['offset']):base+int(e['offset'])+e['size']]
 if name=='dist/renderer/renderer.js':
  s=body.decode();s=s[s.index('})();\n')+len('})();\n'):].lstrip('\n')
  s=s.replace('SDK 遥操（待验收）','开始遥操（原生 manipulation）').replace('等待 SDK 遥操输入链路验收','使用厂商原生控制链，先松开握持扳机再操作')
  body=(root/'renderer_native_gate.js').read_bytes()+b'\n'+s.encode();changed.append(name)
 elif name=='dist/main/main.js':body+=b'\n'+(root/'main_native_gate.js').read_bytes();changed.append(name)
 elif name=='dist/main/preload.js':body+=b'\n'+(root/'preload_native_gate.js').read_bytes();changed.append(name)
 if name in changed and 'integrity'in e:
  n=e['integrity']['blockSize'];e['integrity']={'algorithm':'SHA256','hash':hashlib.sha256(body).hexdigest(),'blockSize':n,'blocks':[hashlib.sha256(body[i:i+n]).hexdigest() for i in range(0,len(body),n)]}
 e['offset']=str(offset);e['size']=len(body);offset+=len(body);data.append(body)
header=json.dumps(tree,separators=(',',':'),ensure_ascii=False).encode();pad=(len(header)+3)//4*4;out=struct.pack('<4I',4,8+pad,4+pad,len(header))+header+b'\0'*(pad-len(header))+b''.join(data);Path(output).write_bytes(out);print(json.dumps({'changed':changed,'sha256':hashlib.sha256(out).hexdigest()}))

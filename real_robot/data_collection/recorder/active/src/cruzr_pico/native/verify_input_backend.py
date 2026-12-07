"""Read-only guard of the input-backend copy and its original factory installation."""
import hashlib,json
from pathlib import Path
ROOT=Path('/home/ubuntu/miaoyi/cruzr_native_manipulation');CLONE=Path('/home/ubuntu/miaoyi/ubt-controller-manipulation-gated')
identity=json.loads((CLONE/'ubt_controller.identity.json').read_text())
for path,digest in [(Path('/opt/ubt/ubt_controller/ubt_controller'),identity['factory_executable_sha256']),(CLONE/'ubt_controller',identity['guarded_executable_sha256'])]:
 if hashlib.sha256(path.read_bytes()).hexdigest()!=digest:raise RuntimeError('Input backend executable identity changed: '+str(path))
for name,digest in identity['guard_sources'].items():
 if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=digest:raise RuntimeError('Input backend guard identity changed: '+name)
if hashlib.sha256((CLONE/'run.sh').read_bytes()).hexdigest()!=identity['launcher_sha256']:raise RuntimeError('Input backend launcher changed')
for name,digest in identity['config_files'].items():
 if hashlib.sha256((CLONE/'config'/name).read_bytes()).hexdigest()!=digest:raise RuntimeError('Input backend configuration changed: '+name)
print('Guarded input backend and original factory installation fingerprints verified')

import hashlib
import io
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from deploy_files import install_bundle


class ReleasePermissions(unittest.TestCase):
    def bundle(self, root, *, bad_hash=False, pin=True):
        script=b'#!/bin/sh\nprintf "fixture only\\n"\n'
        manifest={'controller':'manipulation_controller','files':{'start_input_backend.bash':
            '0'*64 if bad_hash else hashlib.sha256(script).hexdigest()},
            'file_modes':{'start_input_backend.bash':'0755'} if pin else {}}
        archive=root/'release.tar'
        with tarfile.open(archive,'w') as t:
            for name,data in [('start_input_backend.bash',script),('manifest.json',json.dumps(manifest).encode())]:
                item=tarfile.TarInfo(name);item.size=len(data);item.mode=0o644;t.addfile(item,io.BytesIO(data))
        return archive

    def test_release_restores_executable_launcher_even_with_nonexecutable_tar_mode(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);target=root/'target';target.mkdir();p=target/'start_input_backend.bash'
            p.write_text('old');p.chmod(0o664)
            with self.assertRaises(PermissionError):subprocess.run([str(p)],check=True)
            receipt=install_bundle(target,self.bundle(root),root/'backup')
            self.assertEqual(p.stat().st_mode & 0o777,0o755)
            self.assertEqual(subprocess.check_output([str(p)],text=True),'fixture only\n')
            self.assertEqual(receipt['file_modes']['start_input_backend.bash'],'0755')

    def test_bad_hash_or_missing_executable_pin_cannot_replace_existing_files(self):
        for options in [{'bad_hash':True},{'pin':False}]:
            with tempfile.TemporaryDirectory() as d:
                root=Path(d);target=root/'target';target.mkdir();p=target/'start_input_backend.bash'
                p.write_text('unchanged');p.chmod(0o755)
                with self.assertRaises(ValueError):install_bundle(target,self.bundle(root,**options),root/'backup')
                self.assertEqual(p.read_text(),'unchanged');self.assertEqual(p.stat().st_mode & 0o777,0o755)

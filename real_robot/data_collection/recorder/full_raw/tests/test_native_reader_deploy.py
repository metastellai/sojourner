import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from cruzr_pico.recording.native_reader_deploy import (
    DEFAULT_RUNTIME, MOTION_RUNTIME, restore_code, runtime_binary, validate_manifest_sources,
)


class ReaderRebootTests(unittest.TestCase):
    def test_old_binary_manifest_cannot_be_paired_with_new_source(self):
        with self.assertRaisesRegex(RuntimeError,'version mismatch'):
            validate_manifest_sources({'hosts':{'motion':{'source_sha256':'0'*64}}})

    def test_each_reconnect_restores_deleted_runtime_and_preserves_pinned_source(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'persistent/reader';source.parent.mkdir();source.write_bytes(b'pinned reader')
            target=root/'tmp/build/reader';digest=hashlib.sha256(source.read_bytes()).hexdigest()
            entry={'persistent_binary':'/home/walker/cruzr_capture_reader/'+digest+'/reader','binary_sha256':digest}
            def mapped_path(value):
                return source if str(value)==entry['persistent_binary'] else type(root)(value)
            script=restore_code(entry,target=str(target))
            with patch('pathlib.Path',side_effect=mapped_path):
                exec(script,{})
                self.assertEqual(target.read_bytes(),source.read_bytes())
                inode=target.stat().st_ino;exec(script,{})
                self.assertEqual(target.stat().st_ino,inode)
                target.unlink();exec(script,{})
                self.assertEqual(target.read_bytes(),source.read_bytes())
                self.assertEqual(target.stat().st_mode&0o777,0o755)
                source.write_bytes(b'tampered')
                with self.assertRaisesRegex(AssertionError,'Persistent'):exec(script,{})
                self.assertEqual(target.read_bytes(),b'pinned reader')

    def test_motion_runtime_does_not_replace_the_vision_reader(self):
        self.assertEqual(runtime_binary({}),DEFAULT_RUNTIME)
        self.assertEqual(runtime_binary({'runtime_binary':MOTION_RUNTIME}),MOTION_RUNTIME)
        with self.assertRaises(ValueError):
            runtime_binary({'runtime_binary':'/tmp/unreviewed-reader'})

if __name__=='__main__':unittest.main()

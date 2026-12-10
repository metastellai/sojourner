import json
import os
from pathlib import Path
import socket
import struct
import tempfile
import time
import unittest
from cruzr_pico.recording.shared_native import NativeStreamHub, Subscriber, SocketProcess, exact


def read(sock):
    size=struct.unpack('<I',exact(sock,4))[0];event=json.loads(exact(sock,size))
    payload=exact(sock,event['compressed_bytes']);return event,payload


@unittest.skipUnless(hasattr(socket,'SO_PEERCRED'),'Linux credential-checked native fan-out')
class SharedNativeTests(unittest.TestCase):
    def test_late_joiner_gets_catalog_and_original_payload_and_timestamps(self):
        with tempfile.TemporaryDirectory() as folder:
            hub=NativeStreamHub(Path(folder)/'native.sock')
            try:
                hub.publish('vision','cameras',{'event':'ready','catalog':{'camera':{'type':'Image'}},'definitions':{'p/msg/a.msg':'uint8 data'}})
                client=SocketProcess(hub.path,'vision',{'camera':'Image'})
                ready,_=read(client.socket);self.assertEqual(ready['catalog']['camera']['type'],'Image')
                event={'topic':'camera','type':'Image','codec':'zstd','source_receive_wall_ns':123,'source_receive_monotonic_ns':100,'dds_source_timestamp_ns':121,'publisher_gid':'abc','source_sequence':3}
                hub.publish('vision','cameras',event,b'original_compressed_bytes')
                received,payload=read(client.socket)
                for k,v in event.items():self.assertEqual(received[k],v)
                self.assertEqual(payload,b'original_compressed_bytes')
                self.assertEqual(hub.status()['extra_robot_readers'],0)
                hub.disconnect('vision','cameras')
                with self.assertRaises(EOFError):read(client.socket)
                client.close();client.stdout.close()
            finally:hub.close()

    def test_slow_diagnostic_is_disconnected_without_waiting_or_dropping_formal_source(self):
        with tempfile.TemporaryDirectory() as folder:
            hub=NativeStreamHub(Path(folder)/'native.sock',budget=4096)
            try:
                hub.publish('motion','commands',{'event':'ready','catalog':{'command':{'type':'T'}}})
                client=SocketProcess(hub.path,'motion',{'command':'T'});read(client.socket)
                born=time.monotonic();hub.publish('motion','commands',{'topic':'command'},b'x'*8192)
                self.assertLess(time.monotonic()-born,.2)
                self.assertEqual(hub.status()['slow_disconnects'],1)
                self.assertIn(('motion','commands'),hub.ready)
                client.close();client.stdout.close()
            finally:hub.close()

    def test_unsafe_socket_path_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'native.sock';path.write_text('existing data')
            with self.assertRaises(RuntimeError):NativeStreamHub(path)
            self.assertEqual(path.read_text(),'existing data')

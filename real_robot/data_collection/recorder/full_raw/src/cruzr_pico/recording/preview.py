"""Best effort 2 Hz thumbnails; never wait for preview on the recording path."""
import json
from pathlib import Path
import threading
import time


class Preview:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(exist_ok=True)
        self.frames, self.last = {}, {}
        self.recording = None
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def put(self, item):
        topic = item[0]
        if not topic.endswith('/color/raw'): return
        now = time.monotonic()
        with self.lock:
            if now-self.last.get(topic, 0) < .5: return
            self.last[topic] = now
            self.frames[topic] = (item,self.recording)

    def set_recording(self,path):
        with self.lock:self.recording=Path(path) if path is not None else None

    def run(self):
        from PIL import Image
        from rclpy.serialization import deserialize_message
        from rosidl_runtime_py.utilities import get_message
        classes = {}
        while not self.stop.wait(.1):
            with self.lock:
                frames, self.frames = self.frames, {}
            for topic, (item,recording) in frames.items():
                camera = topic.split('/')[3]
                try:
                    cls = classes.setdefault(item[1], get_message(item[1]))
                    msg = deserialize_message(item[2], cls)
                    enc = msg.encoding
                    if not isinstance(enc, str):
                        enc = bytes(enc.data)[:enc.size].split(b'\0')[0].decode()
                    if enc == 'yuv422_yuy2':
                        import numpy as np
                        pixels=np.frombuffer(bytes(msg.data)[:msg.step*msg.height],dtype=np.uint8).reshape(msg.height,msg.step)
                        pixels=pixels[:,:msg.width*2].reshape(msg.height,msg.width//2,4).astype(np.int32)
                        y=np.empty((msg.height,msg.width),dtype=np.int32)
                        y[:,0::2]=pixels[:,:,0];y[:,1::2]=pixels[:,:,2]
                        u=np.repeat(pixels[:,:,1]-128,2,axis=1);v=np.repeat(pixels[:,:,3]-128,2,axis=1)
                        c=np.maximum(y-16,0)
                        rgb=np.stack(((298*c+409*v+128)>>8,(298*c-100*u-208*v+128)>>8,(298*c+516*u+128)>>8),axis=-1)
                        frame=Image.fromarray(np.clip(rgb,0,255).astype(np.uint8),'RGB')
                    else:
                        rawmode = {'rgb8': 'RGB', 'bgr8': 'BGR', 'rgba8': 'RGBA', 'bgra8': 'BGRA', 'mono8': 'L'}[enc]
                        mode = 'L' if enc == 'mono8' else ('RGBA' if 'a8' in enc else 'RGB')
                        frame = Image.frombytes(mode, (msg.width, msg.height), bytes(msg.data)[:msg.step*msg.height],
                                                'raw', rawmode, msg.step)
                    frame = frame.convert('RGB')
                    frame.thumbnail((640, 360))
                    tmp = self.directory/(camera+'.tmp')
                    frame.save(tmp, format='JPEG', quality=65)
                    tmp.replace(self.directory/(camera+'.jpg'))
                    if recording is not None:
                        folder=recording/camera;folder.mkdir(parents=True,exist_ok=True)
                        frame.save(folder/(str(item[3])+'.jpg'),format='JPEG',quality=65)
                    metadata = {'received_wall_ns': item[3], 'width': msg.width, 'height': msg.height}
                    tmp = self.directory/(camera+'.json.tmp')
                    tmp.write_text(json.dumps(metadata)); tmp.replace(self.directory/(camera+'.json'))
                except Exception as error:
                    (self.directory/(camera+'.error')).write_text(str(error))

    def close(self):
        self.stop.set(); self.thread.join(timeout=2)

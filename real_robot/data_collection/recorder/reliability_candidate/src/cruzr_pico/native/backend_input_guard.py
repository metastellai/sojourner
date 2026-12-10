"""Guard the factory input publisher, without replacing its protocol or kinematics libraries."""
import functools,hashlib,importlib,importlib.util,inspect,json,sys
from pathlib import Path
BROADCAST_SHA='5d6560538082383436301ff2ffa7424724fda4f81ed9c2797f2a8b482fe53b2f'
COLLECT_SHA='0b3553fc0dd7eb0c260bf2a6793787ce33d8295ba36ed676ee88acf84569d661'

def wrap_server(cls,read_lease,logger,start_host=None,publisher_type=None):
    original_collect=cls.collect;original_broadcast=cls._broadcast_publisher_states;start_host=cls if start_host is None else start_host;original_start=start_host.start_publisher
    auto_code=original_broadcast.__code__
    def reset_start_state(self):
        if isinstance(getattr(self,'collect_msg',None),dict):self.collect_msg.get('content',{})['operation_type']=1
    @functools.wraps(original_collect)
    def collect(self,message):
        try:operation=int(message.get('content',{}).get('operation_type'))
        except (TypeError,ValueError):return None
        if operation==2:
            automatic=sys._getframe(1).f_code is auto_code
            supported=publisher_type is None or isinstance(getattr(self,'publisher',None),publisher_type)
            if automatic or not supported or not read_lease():
                reset_start_state(self)
                reason='automatic device-online entry disabled' if automatic else 'Native manipulation input permission unavailable or unsupported input device'
                if getattr(self,'_cruzr_guard_reason',None)!=reason:logger.warning('Native manipulation input guard: '+reason);self._cruzr_guard_reason=reason
                return None
            self._cruzr_guard_reason=None
        return original_collect(self,message)
    @functools.wraps(original_start)
    def start(*args,**kwargs):
        if not read_lease():logger.warning('Native manipulation input guard: denied publisher start without Native manipulation permission');return None
        return original_start(*args,**kwargs)
    @functools.wraps(original_broadcast)
    async def broadcast(self,*args,**kwargs):
        if getattr(getattr(self,'publisher',None),'is_running',False) and not read_lease():
            logger.warning('Native manipulation input guard: permission expired, stopping input publisher')
            original_collect(self,{'type':'collect','content':{'operation_type':1}})
            reset_start_state(self)
        return await original_broadcast(self,*args,**kwargs)
    cls.collect=collect;start_host.start_publisher=start;cls._broadcast_publisher_states=broadcast

def install(root,expected):
    root=Path(root)
    for name,digest in expected.items():
        if hashlib.sha256((root/name).read_bytes()).hexdigest()!=digest:raise RuntimeError('Native manipulation input guard source identity changed: '+name)
    spec=importlib.util.spec_from_file_location('_cruzr_input_lease',root/'input_lease.py');lease=importlib.util.module_from_spec(spec);spec.loader.exec_module(lease)
    module=importlib.import_module('websocket_server');cls=module.WebsocketServer
    if hashlib.sha256(cls._broadcast_publisher_states.__code__.co_code).hexdigest()!=BROADCAST_SHA or hashlib.sha256(cls.collect.__code__.co_code).hexdigest()!=COLLECT_SHA:raise RuntimeError('Factory input backend changed; refuse unreviewed entry points')
    if inspect.iscoroutinefunction(cls.collect) or inspect.iscoroutinefunction(module.PicoPublisher.start_publisher):raise RuntimeError('Unexpected factory publisher protocol')
    wrap_server(cls,lease.read_lease,module.logger,module.PicoPublisher,module.PicoPublisher)
    return {'guard':'native_manipulation_input_only','factory_module_bytecode_modified':False,'automatic_entry_disabled':True,'native_permission_required':True}

def self_test_factory_behavior():
    """Run the original polling code against fake publishers, never a robot or Pico device."""
    import asyncio,queue,time,types
    module=importlib.import_module('websocket_server')
    original=module.WebsocketServer._broadcast_publisher_states.__wrapped__
    state=types.SimpleNamespace(model_dump_json=lambda:'{}')
    def error(*args):raise RuntimeError('Factory fixture mismatch: '+str(args))
    logger=types.SimpleNamespace(info=lambda *a:None,warning=lambda *a:None,error=error)
    globals_copy={**original.__globals__,'logger':logger,'device_status':types.SimpleNamespace(get_current_state=lambda publisher:state)}
    polling=types.FunctionType(original.__code__,globals_copy)
    class Dummy:
        _broadcast_publisher_states=polling
        def __init__(self):
            self.lock=asyncio.Lock();self.clients={1:1};self.calls=[];self.collect_msg={'content':{'operation_type':1}};self.device_status=state;self.release_timeout=999;self.timeout=999;self.last_client_online_time=time.time()
            self.publisher=types.SimpleNamespace(queue=queue.SimpleQueue(),is_running=False,sender=None,config=types.SimpleNamespace(transmit_type=module.motion_utils.TransmitType.LOCAL),device_type=lambda:'pico',check_connect_state=lambda:True,last_activate_time=lambda:0.)
        def dectect_and_switch(self):pass
        def device_type(self):return 'pico'
        def get_current_state(self):return '{}'
        async def _broadcast_data(self,*args):pass
        def start_publisher(self):self.publisher.is_running=True
        def collect(self,message):
            op=message['content']['operation_type'];self.calls.append(op)
            if op==2:self.start_publisher()
            else:self.publisher.is_running=False
    async def run():
        baseline=Dummy();await baseline._broadcast_publisher_states()
        if baseline.calls!=[2] or not baseline.publisher.is_running:raise RuntimeError('Factory auto-entry baseline did not reproduce')
        valid=[False];wrap_server(Dummy,lambda:valid[0],logger)
        guarded=Dummy();await guarded._broadcast_publisher_states();valid[0]=True;await guarded._broadcast_publisher_states()
        if guarded.calls or guarded.publisher.is_running:raise RuntimeError('Factory auto-entry guard failed')
        guarded.collect({'content':{'operation_type':2}})
        if not guarded.publisher.is_running:raise RuntimeError('Explicit permitted entry was blocked')
        valid[0]=False;await guarded._broadcast_publisher_states()
        if guarded.publisher.is_running or guarded.calls!=[2,1]:raise RuntimeError('Input permission loss was not contained')
    asyncio.run(run())
    return {'original_factory_polling_executed':True,'automatic_entry_baseline_reproduced':True,'automatic_entry_blocked_even_with_live_lease':True,'explicit_permitted_entry_works':True,'lease_loss_stops_and_cannot_auto_restart':True,'actual_device_publishers_created':0}

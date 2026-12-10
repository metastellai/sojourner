"""One ListControllers request, bounded by lifetime, stdin owner and resource policy.

No writes to controller services. Output is an audit, never a motion permit.
The caller keeps stdin open; EOF means the owner has exited.
"""
import fcntl,json,os,resource,signal,stat,sys,threading,time
from pathlib import Path

def main():
    sys.path.insert(0,'/tmp')
    from resource_policy import require_headroom
    from auxiliary_guard import LIMITS,usage_kib
    require_headroom()
    lock=os.open('/tmp/cruzr_native_python_inspection.lock',os.O_CREAT|os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,0o644)
    if not stat.S_ISREG(os.fstat(lock).st_mode):raise RuntimeError('Invalid inspection lock')
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    cap=LIMITS['inspection'][1]*1024**2
    resource.setrlimit(resource.RLIMIT_AS,(cap,cap))
    stop=threading.Event();closing=[False]
    def terminate(signum,_):
        if not closing[0]:raise SystemExit(128+signum)
    for sig in (signal.SIGTERM,signal.SIGINT):signal.signal(sig,terminate)
    def owner():
        # No publisher or registration occurs on this thread.
        try:
            while os.read(0,1):pass
        except OSError:pass
        if not stop.is_set():os.kill(os.getpid(),signal.SIGTERM)
    def budget():
        deadline=time.monotonic()+9
        while not stop.wait(.1):
            try:
                require_headroom()
                if time.monotonic()<deadline and usage_kib()<=LIMITS['inspection'][0]*1024:continue
            except (OSError,ValueError,RuntimeError,KeyError):pass
            os.kill(os.getpid(),signal.SIGTERM);return
    threading.Thread(target=budget,daemon=True).start()
    import rosa
    from rosa_control_msgs.srv import ListControllers
    initialized=False;spin=None
    try:
        rosa.init();initialized=True
        # rosa.init installs vendor signal handlers. Install the owner's
        # cooperative cleanup handlers afterwards so EOF actually interrupts.
        for sig in (signal.SIGTERM,signal.SIGINT):signal.signal(sig,terminate)
        threading.Thread(target=owner,daemon=True).start()
        node=rosa.Node('cruzr_manual_controller_audit_once',anonymous=True)
        client=node.create_client(ListControllers,'/mc/controller_manager/list_controllers')
        spin=threading.Thread(target=rosa.spin,args=(node,),daemon=True);spin.start()
        if not client.wait_service(1000):raise RuntimeError('Controller inventory service timeout')
        response_ready=threading.Event()
        future=client.call_async(ListControllers.Request(),lambda *_:response_ready.set())
        if not response_ready.wait(1.5):raise RuntimeError('Controller inventory request timeout')
        response=client.get_result(future)
        if response is None:raise RuntimeError('Controller inventory returned no response')
        result=json.loads(ListControllers.Response.getTypeHelper().msg_to_json(response))
    finally:
        closing[0]=True
        if initialized:rosa.shutdown()
        if spin is not None:
            spin.join(2)
            if spin.is_alive():raise RuntimeError('ROSA spin failed to exit')
        stop.set()
    print('CRUZR_MANUAL_INVENTORY='+json.dumps({'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip(),'wall_ns':time.time_ns(),'monotonic_ns':time.monotonic_ns(),'pid':os.getpid(),'reply':result,'motion_requests_sent':0,'shutdown_completed':True}),flush=True)

if __name__=='__main__':main()

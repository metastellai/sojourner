// Fixed vendor-only IPC. Only an explicit matching-session heartbeat renews control permission.
(() => {
  let queue=Promise.resolve();
  for(const [channel,operation] of [['ready','start'],['stop','stop'],['status','status'],['enable','enable'],['heartbeat','heartbeat']]){
    require('electron').ipcMain.handle('cruzr-vendor-so:'+channel,async(_event,session)=>{
      if(session!==undefined&&!/^[0-9a-f]{32}$/.test(session))throw Error('invalid session identity');
      if(['enable','heartbeat'].includes(operation)&&!session)throw Error('session identity required');
      const run=()=>new Promise((resolve,reject)=>{
        const args=['/home/ubuntu/miaoyi/cruzr_native_manipulation/control_from_p6000.py',operation];if(session)args.push('--session',session);
        require('child_process').execFile('/usr/bin/python3',args,{timeout:75000,maxBuffer:131072},(error,stdout,stderr)=>{
          if(error)return reject(Error((stderr||stdout||error.message).slice(-1600)));
          try{const value=JSON.parse(stdout.trim().split('\n').pop());if(value.backend!=='native_manipulation')throw Error('厂商 IK 身份检查失败');resolve(value);}catch(error){reject(error);}
        });
      });
      queue=queue.catch(()=>{}).then(run);return queue;
    });
  }
})();

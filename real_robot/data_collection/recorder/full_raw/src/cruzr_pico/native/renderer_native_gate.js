/* Factory-only teleop startup, session-bound permissions, cancellation and bounded backend confirmation. */
(() => {
  window.cruzrHeartbeatRecoveryPolicy=Object.freeze({schema:'same_session_input_reconnect_v2',max_retry:1,verification_budget_ms:2000});
  window.cruzrADeliveryPolicy=Object.freeze({schema:'a_delivery_receipt_v1',robot_receipt_is_motion_completion:false});
  window.cruzrMotionPausePolicy=Object.freeze({schema:'native_target_hold_v1',reject_request_keeps_session:true});
  const audit={peers:[],channels:[]};window.cruzrDataChannelAudit=audit;
  if(window.RTCPeerConnection){const Peer=window.RTCPeerConnection;window.RTCPeerConnection=class extends Peer{constructor(...args){super(...args);audit.peers.push(this);}createDataChannel(...args){const c=super.createDataChannel(...args);audit.channels.push(c);return c;}};}
  const NativeSocket=window.WebSocket,nativeSend=NativeSocket.prototype.send,nativeListen=NativeSocket.prototype.addEventListener;
  const states=new WeakMap(),devices=new WeakMap(),quarantined=new WeakSet(),active=new Set();let serial=Promise.resolve(),checking=false;
  const isControl=socket=>/^ws:\/\/(127\.0\.0\.1|localhost):8082\//.test(socket.url+'/');
  const gateAudit=[];window.cruzrVendorGateAudit=gateAudit;
  function status(phase,text,session=null){
    const value={phase,text,session,wall_ms:Date.now()};window.cruzrVendorGateStatus=value;
    gateAudit.push(value);if(gateAudit.length>100)gateAudit.shift();
    try{window.__electronLog?.sendToMain({level:'info',data:['[Vendor 原生 manipulation gate]',value]});}catch(error){console.error(error);}
    const doc=window.document;if(!doc?.body)return;
    let bar=doc.getElementById('cruzr-vendor-sdk-status');
    if(!bar){bar=doc.createElement('div');bar.id='cruzr-vendor-sdk-status';bar.setAttribute('role','status');bar.style.cssText='position:fixed;top:0;left:0;right:0;z-index:10000;padding:8px 16px;font:16px sans-serif;color:white;background:#734e13;text-align:center';doc.body.appendChild(bar);}
    bar.textContent=text;bar.style.background=phase==='enabled'?'#176340':'#734e13';
  }
  status('idle','输入未启动，A键暂不可用；请先连接遥操输入。');
  const enqueue=fn=>(serial=serial.catch(()=>{}).then(fn));
  const current=(socket,state)=>states.get(socket)===state&&!state.cancelled;
  const ownsInput=state=>state&&!state.cancelled&&state.session&&['backend','enabling','initializing','enabled'].includes(state.phase);
  const anyOwned=()=>[...active].some(socket=>ownsInput(states.get(socket)));
  const recoveryReady=(value,state)=>value?.backend==='native_manipulation'&&value.ready===true&&value.session===state.session&&value.mode==='teleop'&&value.input_session_live===true&&value.motion_guard?.ready===true&&value.motion_guard?.writer_ready===true&&value.motion_guard?.fault===false&&state.guardIdentity&&guardIdentity(value)===state.guardIdentity;
  const sendStop=socket=>{if(socket.readyState===NativeSocket.OPEN)nativeSend.call(socket,JSON.stringify({type:'collect',content:{operation_type:1}}));};
  function cancel(socket,notify=false){
    const state=states.get(socket);if(!state||state.cancelled)return;
    state.cancelled=true;clearTimeout(state.timer);clearTimeout(state.enableTimer);clearTimeout(state.reconnectTimer);active.delete(socket);
    if(notify)sendStop(socket);
    status('idle','遥操输入已停止，A键暂不可用；请先恢复输入连接并松开握持扳机。');
    if(state.session)enqueue(()=>window.cruzrVendorSDK.stop(state.session)).catch(console.error);
    // An in-flight ready call cleans up its returned session before the next queued start.
  }
  function fail(socket,state,error){if(!current(socket,state))return;cancel(socket,true);status('failed','原生 manipulation 遥操已停止：'+error.message+'；请根据顶部提示处理后重新启动。');}
  function initialized(socket,state){
    if(!current(socket,state))return;
    cancel(socket,true);
    status('awaiting_static_check','原生输入初始化已完成，等待静止连续性检查；尚未放行运动。');
  }
  function guardIdentity(value){
    const guard=value?.motion_guard;
    return Number.isSafeInteger(guard?.pid)&&guard.pid>0&&Number.isSafeInteger(guard?.start_ticks)&&guard.start_ticks>0
      ?`${guard.pid}:${guard.start_ticks}`:null;
  }
  async function heartbeatWithRecovery(socket,state){
    const clock=window.performance?.now?.bind(window.performance);
    const began=clock?clock():null;
    try{return await window.cruzrVendorSDK.heartbeat(state.session);}
    catch(error){
      // Only a rejected RPC gets one retry. Explicit not-ready/fault replies
      // are handled by the caller and never enter this recovery path.
      if(!current(socket,state)||!state.everEnabled||!state.guardIdentity||began===null)throw error;
      const withinBudget=()=>{const age=clock()-began;return age>=0&&age<2000;};
      if(!withinBudget())throw error;
      const observed=await window.cruzrVendorSDK.status(); // Read-only: cannot renew either lease.
      if(!current(socket,state))return null;
      if(!withinBudget()||socket.readyState!==NativeSocket.OPEN
          ||observed?.backend!=='native_manipulation'||observed.ready!==true
          ||observed.session!==state.session||observed.mode!=='teleop'
          ||observed.input_session_live!==true
          
          ||observed.motion_guard?.ready!==true||observed.motion_guard?.writer_ready!==true
          ||observed.motion_guard?.fault!==false||guardIdentity(observed)!==state.guardIdentity)throw error;
      state.holdLabel='通信短暂波动，当前会话已核验，正在重试心跳。';
      status('holding',state.holdLabel,state.session);
      // No Start/enable, lease extension, fault clearing or new session here.
      // The normal heartbeat still enforces live leases and every robot gate.
      return await window.cruzrVendorSDK.heartbeat(state.session);
    }
  }
  function scheduleReconnect(socket,state){
    if(!current(socket,state)||!state.everEnabled||state.reconnectTimer||socket.readyState===NativeSocket.OPEN)return;
    state.reconnectTimer=setTimeout(()=>{
      state.reconnectTimer=null;if(!current(socket,state)||socket.readyState===NativeSocket.OPEN)return;
      // The existing desktop owns this session. Reconnect only its local input
      // transport; never call ready/Start or recreate a remote owner.
      new window.WebSocket(socket.url);
    },1000);
  }
  function adoptTransport(socket){
    if(!isControl(socket)||socket.readyState!==NativeSocket.OPEN||states.get(socket))return;
    for(const previous of [...active]){
      const state=states.get(previous);
      if(!current(previous,state)||!state.everEnabled||!state.transportLost||previous.url!==socket.url)continue;
      clearTimeout(state.reconnectTimer);state.reconnectTimer=null;
      states.delete(previous);active.delete(previous);states.set(socket,state);active.add(socket);
      state.transportLost=false;state.backendPending=true;state.resuming=true;
      status('holding','输入连接已接回，正在核验原会话；保持上一条目标。',state.session);
      nativeSend.call(socket,JSON.stringify({type:'detect',content:{}}));return;
    }
  }
  function backendPaused(socket,state){
    if(!current(socket,state))return;
    state.backendPending=true;state.resuming=true;clearTimeout(state.enableTimer);
    status('holding','输入后端暂时中断，连接意图保留；恢复后松开再握住即可继续，无需点 Start。',state.session);
  }
  function resumeBackend(socket,state,value){
    if(!state.backendPending||socket.readyState!==NativeSocket.OPEN)return;
    if(!recoveryReady(value,state))throw Error('原会话或原生控制权未通过恢复核验');
    const now=Date.now();if(state.backendRetryAt&&now-state.backendRetryAt<1000)return;
    state.backendRetryAt=now;state.backendPending=false;state.resuming=true;state.phase='backend';
    status('holding','原会话核验通过，正在恢复输入；请松开双手握持键。',state.session);
    nativeSend.call(socket,state.startMessage);nativeSend.call(socket,JSON.stringify({type:'detect',content:{}}));
  }
  function aReceipt(state,value){
    const local=value?.a_delivery,guard=value?.motion_guard;
    if(!local||!Number.isSafeInteger(local.right_a_presses)||!Number.isSafeInteger(guard?.factory_homing_requests))return null;
    const key=`${local.backend_pid}:${local.source_id}:${guardIdentity(value)}`;
    const now=window.performance?.now?.()??Date.now();
    if(state.aKey!==key){state.aKey=key;state.aLocal=local.right_a_presses;state.aRemote=guard.factory_homing_requests;state.aPending=null;state.aReceiptLabel=null;return null;}
    if(local.right_a_presses<state.aLocal||guard.factory_homing_requests<state.aRemote){state.aKey=null;state.aPending=null;state.aReceiptLabel=null;return null;}
    if(local.right_a_presses>state.aLocal){const delta=local.right_a_presses-state.aLocal;state.aLocal=local.right_a_presses;state.aPending={began:now,expected:state.aRemote+delta};state.aReceiptLabel=null;}
    if(state.aPending){
      if(guard.factory_homing_requests>=state.aPending.expected){state.aPending=null;state.aReceiptLabel=guard.homing_handover_rejected?'机器人已收到A，但归位衔接被拒绝；保持当前位置，请松手后重试。':'机器人已收到A归位请求；请等待实际到位后再握持。';}
      else if(now-state.aPending.began>=3000)state.aReceiptLabel='A已到达输入后端，但机器人尚未确认；保持当前位置，请松开握持并检查输入与模式。';
      else state.aReceiptLabel='已收到A，正在等待机器人确认归位请求。';
    }
    if(state.aReceiptLabel&&!state.aPending&&guard.homing_handover_rejected)state.aReceiptLabel='机器人已收到A，但归位衔接被拒绝；保持当前位置，请松手后重试。';
    state.aRemote=guard.factory_homing_requests;
    if(state.aReceiptLabel&&guard.factory_homing_mask===0&&!state.aPending&&!guard.homing_handover_rejected){
      const goals={left_arm:[0,-.15,-1.57,-1.57,2.88,0,0],right_arm:[0,-.15,1.57,-1.57,-2.88,0,0]};
      const atReady=Object.entries(goals).every(([name,q])=>{const g=guard.groups?.[name];return g&&g.feedback_age_s>=0&&g.feedback_age_s<.15&&[g.q,g.feedback_q].every(a=>Array.isArray(a)&&a.length===7&&a.every((x,i)=>Number.isFinite(x)&&Math.abs(x-q[i])<=.01));});
      if(atReady)state.aReceiptLabel='双臂已到ready pose；请松开再握住扳机，重新遥操。';
    }
    if(guard.grips_held_mask&&!guard.factory_homing_mask&&!state.aPending)state.aReceiptLabel=null;
    return state.aReceiptLabel;
  }
  async function enableInput(socket,state){
    if(!current(socket,state))return;
    const result=await window.cruzrVendorSDK.enable(state.session);
    if(result?.initialization_complete&&result.session===state.session){initialized(socket,state);return;}
    if(!result?.ready||result.session!==state.session)throw Error('原生 manipulation 会话未确认');
    if(!current(socket,state))return;
    if(state.everEnabled&&!recoveryReady(result,state))throw Error('原生会话身份改变，不能自动接回');
    state.guardIdentity=guardIdentity(result)||state.guardIdentity;
    aReceipt(state,result);
    if(result.mode==='initialization'){
      if(state.phase!=='initializing'){clearTimeout(state.timer);state.timer=setTimeout(()=>fail(socket,state,Error('输入初始化90秒超时，未放行运动')),90000);}
      state.phase='initializing';
      status('initializing','仅初始化输入，尚未放行运动：请松开双手握持键，再按一次Y，保持手柄不动。',state.session);
      state.enableTimer=setTimeout(()=>enqueue(()=>enableInput(socket,state)).catch(error=>fail(socket,state,error)),250);return;
    }
    if(!result.motion_enabled){
      status('enabling',result.input_ready?'原生 manipulation 控制器已确认，请先松开双手握持扳机。':'原生 manipulation 控制器已确认，等待实时手柄数据。',state.session);
      state.enableTimer=setTimeout(()=>enqueue(()=>enableInput(socket,state)).catch(error=>fail(socket,state,error)),250);return;
    }
    clearTimeout(state.timer);state.phase='enabled';state.everEnabled=true;state.resuming=false;state.backendPending=false;status('enabled',result.motion_guard?.commissioning_window?'原生遥操已开启；同一会话心跳正常时持续运行，不再按3分钟自动结束；尚未标记动态验收通过。':'原生 manipulation 遥操已就绪；输入已确认；使用厂商原生握持控制。',state.session);
  }

  window.WebSocket=class extends NativeSocket{
    constructor(...args){
      super(...args);
      nativeListen.call(this,'open',()=>adoptTransport(this));
      nativeListen.call(this,'close',()=>{
        const state=states.get(this);
        if(state&&current(this,state)&&state.everEnabled){
          state.transportLost=true;backendPaused(this,state);scheduleReconnect(this,state);
        }else if(state)cancel(this);
        else for(const previous of [...active]){const pending=states.get(previous);if(pending?.transportLost)scheduleReconnect(previous,pending);}
      });
      nativeListen.call(this,'message',event=>{
        try{
          const message=JSON.parse(event.data);if(isControl(this))adoptTransport(this);const state=states.get(this);
          if(isControl(this)&&message.type==='detect'&&message.content){
            devices.set(this,message.content.control_device);
            if(message.content.operation_type===1){
              quarantined.delete(this);
              if((!state||!current(this,state))&&!anyOwned()&&!['awaiting_static_check','failed'].includes(window.cruzrVendorGateStatus?.phase))status('idle','输入未启动，A键暂不可用；请先连接遥操输入。');
            }
            if(message.content.operation_type===2&&!anyOwned()){
              if(!quarantined.has(this)){
                quarantined.add(this);
                if(state&&current(this,state))fail(this,state,Error('输入后端在 原生 manipulation 就绪前进入了遥操'));
                else sendStop(this);
                nativeSend.call(this,JSON.stringify({type:'detect',content:{}}));
                status('unowned_backend','检测到未接管的遥操，已请求退出。请先松开握持扳机。');
              }
              return;
            }
            if(state&&current(this,state)){
              if((state.phase==='backend'||(state.everEnabled&&state.resuming&&state.backendPending))&&message.content.operation_type===2){
                state.backendPending=false;state.phase='enabling';
                enqueue(()=>enableInput(this,state)).catch(error=>fail(this,state,error));
              }else if(message.content.operation_type===1){
                if(state.everEnabled)backendPaused(this,state);
                else if(state.session&&['backend','enabling'].includes(state.phase)){
                  state.backendPending=true;state.resuming=true;state.phase='backend';
                  status('holding','输入后端尚未就绪，目标保持、会话保留；等待有效输入自动接续。',state.session);
                }else if(state.phase==='initializing')cancel(this);
              }
            }
          }
          if(message.type==='collect'&&state&&current(this,state)&&state.phase==='backend')nativeSend.call(this,JSON.stringify({type:'detect',content:{}}));
        }catch(error){console.error(error);}
      });
    }
  };
  NativeSocket.prototype.send=function(data){
    let message;try{message=JSON.parse(data);}catch(_){return nativeSend.call(this,data);}
    if(!isControl(this)||message.type!=='collect')return nativeSend.call(this,data);
    const operation=message.content?.operation_type;
    if(operation===1){for(const owned of [...active])cancel(owned);return nativeSend.call(this,data);}
    if(operation!==2)return window.alert('无效遥操模式，已拒绝。');
    if(quarantined.has(this))return window.alert('尚未确认退出原有遥操，请先松开握持并等待退出确认。');
    if(devices.get(this)!=='pico'||message.content.has_gloves||message.content.arm_type==='hand')return window.alert('当前厂商 .so IK 链路支持 Pico 双臂输入。');
    if(!window.cruzrVendorSDK)return window.alert('厂商 .so IK 接口未加载。');
    const previous=states.get(this);
    if(previous&&!previous.cancelled)return;
    if(active.size)return window.alert('已有遥操输入会话，请先停止。');
    const state={phase:'starting',cancelled:false,session:null,timer:null,startMessage:data};states.set(this,state);active.add(this);status('starting','正在检查原生 manipulation，请保持手柄松开。');
    enqueue(async()=>{
      if(!current(this,state))return;
      const result=await window.cruzrVendorSDK.ready();
      if(!result?.ready||result.backend!=='native_manipulation'||!/^[0-9a-f]{32}$/.test(result.session||''))throw Error('厂商 原生 manipulation 未就绪');
      state.session=result.session;
      state.guardIdentity=guardIdentity(result);
      if(!current(this,state)||this.readyState!==NativeSocket.OPEN){await window.cruzrVendorSDK.stop(state.session);return;}
      state.phase='backend';status('backend','原生 manipulation 控制器已确认，正在确认遥操输入。',state.session);
      state.timer=setTimeout(()=>{
        state.timer=null;if(!current(this,state))return;
        state.backendPending=true;state.resuming=true;
        status('holding','输入后端10秒内尚未确认，目标保持、会话保留；输入恢复后自动接续。',state.session);
        nativeSend.call(this,JSON.stringify({type:'detect',content:{}}));
      },10000);
      nativeSend.call(this,data);nativeSend.call(this,JSON.stringify({type:'detect',content:{}}));
    }).catch(error=>fail(this,state,error));
  };
  setInterval(async()=>{
    if(checking||!active.size)return;checking=true;
    try{
      for(const socket of [...active]){
        const state=states.get(socket);if(!state||!current(socket,state)||!state.session)continue;
        try{const value=await heartbeatWithRecovery(socket,state);if(!current(socket,state))continue;if(value?.initialization_complete&&value.session===state.session){initialized(socket,state);continue;}if(!value?.ready||value.session!==state.session)throw Error(value.motion_guard?.display_reason||'厂商 原生 manipulation 会话已停止');
          if(state.everEnabled&&state.resuming&&!recoveryReady(value,state))throw Error('原生会话身份改变，不能自动接回');
          resumeBackend(socket,state,value);
          if(state.phase==='enabled'&&!state.transportLost){
            const guard=value.motion_guard||{};
            const aLabel=aReceipt(state,value);
            const held=!!aLabel||guard.motion_paused===true||!value.input_ready||guard.input_gap_active||guard.input_regrip_required||guard.ik_regrip_required||guard.ik_target_hold||guard.command_target_paused||(guard.homing_handover_rejected&&!guard.grips_held_mask);
            const label=aLabel||(guard.input_gap_active&&!guard.input_regrip_required?'输入中断，目标保持；有效新输入恢复后自动平滑接续。':!value.input_ready?'输入暂时中断，目标保持、连接保留；有效输入恢复后自动接续。':guard.display_reason||'目标暂时保持，连接保留；有效输入、新解与反馈条件恢复后自动接续。');
            if(held&&state.holdLabel!==label){state.holdLabel=label;status('holding',label,state.session);}
            else if(!held&&state.holdLabel){state.holdLabel=null;status('enabled','输入已恢复，原生遥操继续运行；请先小幅操作。',state.session);}
          }}
        catch(error){fail(socket,state,error);}
      }
    }finally{checking=false;}
  },1000);
})();

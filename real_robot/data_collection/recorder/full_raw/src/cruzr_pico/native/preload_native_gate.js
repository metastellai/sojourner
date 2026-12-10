require('electron').contextBridge.exposeInMainWorld('cruzrVendorSDK', {
  ready:()=>require('electron').ipcRenderer.invoke('cruzr-vendor-so:ready'),
  stop:session=>require('electron').ipcRenderer.invoke('cruzr-vendor-so:stop',session),
  status:()=>require('electron').ipcRenderer.invoke('cruzr-vendor-so:status'),
  enable:session=>require('electron').ipcRenderer.invoke('cruzr-vendor-so:enable',session),
  heartbeat:session=>require('electron').ipcRenderer.invoke('cruzr-vendor-so:heartbeat',session)
});

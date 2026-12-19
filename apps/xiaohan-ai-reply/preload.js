// 预加载桥：只暴露设置页需要的接口，页面不直接接触 Node
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('xh', {
  getState: () => ipcRenderer.invoke('xh:get-state'),
  testRemote: (url) => ipcRenderer.invoke('xh:test-remote', url),
  chooseMode: (payload) => ipcRenderer.invoke('xh:choose-mode', payload),
  saveSettings: (payload) => ipcRenderer.invoke('xh:save-settings', payload),
  retry: () => ipcRenderer.invoke('xh:retry'),
  openDataDir: () => ipcRenderer.invoke('xh:open-data-dir'),
  openLog: () => ipcRenderer.invoke('xh:open-log'),
  onShowView: (cb) => ipcRenderer.on('xh:show-view', (_e, view, extra) => cb(view, extra)),
});

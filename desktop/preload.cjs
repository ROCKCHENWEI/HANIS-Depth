/*
 * [INPUT]: 渲染进程的文件选择、队列和产品操作。
 * [OUTPUT]: 由 Electron 主进程实现的最小授权接口。
 * [POS]: 将本地文件能力限制在验证过的进程间通信。
 * [PROTOCOL]: Update this header on change, then check AGENTS.md
 */

const { contextBridge, ipcRenderer, webUtils } = require('electron');
const invoke = (operation, ...args) => ipcRenderer.invoke('hanis:' + operation,...args);
contextBridge.exposeInMainWorld('hanis', {
  ready:() => invoke('ready'), pick:() => invoke('pick'), output:() => invoke('output'),
  cache:() => invoke('cache'), open:() => invoke('open'),
  drop:files => invoke('dropped', files.map(file => webUtils.getPathForFile(file)).filter(Boolean)),
  run:(files, options) => invoke('run', files, options),
  observe:callback => ipcRenderer.on('hanis:queue', (_, queue) => callback(queue)),
  inspect:id => invoke('inspect',id),
  operate:(id, action, value) => invoke('operate',id,action,value),
  save:(id, key) => invoke('save',id,key),
});

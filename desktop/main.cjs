/*
 * [INPUT]: 桌面文件选择、任务设置以及 HANIS 工作进程的事件。
 * [OUTPUT]: 单任务队列、授权媒体、视频导出选项与同步对照数据。
 * [POS]: 主进程执行系统操作，渲染进程只接收明确的 IPC 接口。
 * [PROTOCOL]: Update this header on change, then check AGENTS.md
 */

const { app, BrowserWindow, dialog, ipcMain, protocol, session, shell } = require('electron');
const { spawn } = require('node:child_process');
const { randomUUID } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { createInterface } = require('node:readline');
const { Media, projectFile } = require('./media.cjs');
const { resolveRuntime, verifyRuntime } = require('./runtime.cjs');

protocol.registerSchemesAsPrivileged([{scheme:'hanis', privileges:{
  standard:true, secure:true, supportFetchAPI:true, stream:true,
}}]);

const imageExtensions = ['jpg','jpeg','png','heic','heif','webp','tif','tiff','avif','bmp'];
const videoExtensions = ['mp4','mov'];
const limits = new Set([...imageExtensions,...videoExtensions].map(ext => '.' + ext));
const media = new Media();
const queue = new Map();
const picked = new Set();
const folders = new Set();
let window, active, nextDirectory;

function runtime() {
  return resolveRuntime({appDirectory:__dirname,resources:process.resourcesPath,
    platform:process.platform,isPackaged:app.isPackaged,pythonOverride:process.env.HANIS_PYTHON});
}

function status() {
  if (window && !window.isDestroyed()) {
    window.webContents.send('hanis:queue', [...queue.values()].map(({args,...item}) => item));
  }
}

function enqueue(item, args) {
  const row = {id:randomUUID(), state:'waiting', progress:{}, ...item, args};
  queue.set(row.id,row);
  status();
  runNext();
  return row.id;
}

function runNext() {
  if (active) return;
  const row = [...queue.values()].find(item => item.state === 'waiting');
  if (!row) return;
  let resources;
  try { resources = verifyRuntime(runtime()); }
  catch(error) {
    row.state = 'failed';
    row.error = error.message;
    status();
    queueMicrotask(runNext);
    return;
  }
  row.state = 'running';
  status();
  const argv = ['-B',resources.script,...(resources.weights ? ['--weights',resources.weights] : []),
    ...row.args];
  const child = spawn(resources.python, argv, {cwd:path.dirname(resources.script),
    env:{...process.env,PYTHONUTF8:'1',PYTHONUNBUFFERED:'1',PYTHONPATH:resources.imports},
    stdio:['ignore','pipe','pipe'],windowsHide:true});
  active = {row,child};
  let tail = '';
  let timing;
  child.stderr.on('data', data => { tail = (tail + data.toString()).slice(-3000); });
  createInterface({input:child.stdout}).on('line', line => {
    let payload;
    try { payload = JSON.parse(line); } catch { return; }
    if (payload.event === 'progress') {
      const now = Date.now();
      if (!timing || timing.stage !== payload.stage || payload.done < timing.start) {
        timing = {stage:payload.stage,start:payload.done,at:now};
      }
      const measured = payload.done - timing.start;
      if (measured >= 3 && payload.total > payload.done) {
        payload.eta = Math.round((now - timing.at) * (payload.total - payload.done) / (1000 * measured));
      }
      row.progress = payload;
    }
    if (payload.event === 'result') row.state = 'done';
    if (payload.event === 'cancelled') row.state = 'cancelled';
    if (payload.event === 'error') row.error = payload.message;
    status();
  });
  child.on('error', error => { row.error = error.message; });
  child.on('close', code => {
    row.state = code === 0 ? 'done' : code === 130 || row.state === 'cancelled' ? 'cancelled' : 'failed';
    if (row.state === 'failed' && !row.error) row.error = tail.trim().split('\n').at(-1) || '工作进程未完成';
    active = null;
    status();
    runNext();
  });
}

function chooseDirectory(title) {
  return dialog.showOpenDialog(window, {title,properties:['openDirectory','createDirectory']})
    .then(result => result.filePaths[0] || null);
}

function authoriseFile(filename) {
  const absolute = fs.realpathSync(filename);
  if (!limits.has(path.extname(absolute).toLowerCase()) || !fs.statSync(absolute).isFile()) {
    throw new Error('仅支持选定格式的本地图片或视频');
  }
  picked.add(absolute);
  return {path:absolute,name:path.basename(absolute)};
}

function jobView(root) {
  const file = projectFile(root,'job.json');
  const record = JSON.parse(fs.readFileSync(file, 'utf8'));
  if (record.version !== 1 || !['photo','video'].includes(record.kind)) throw new Error('无效的 HANIS 任务');
  const output = {};
  for (const [key, value] of Object.entries(record.outputs || {})) {
    if (key === 'frames') {
      output[key] = {count:value.count};
      continue;
    }
    let url = null;
    try { if (value.path) url = media.url(projectFile(root,value.path)); }
    catch (error) { if (record.kind !== 'video' || error.code !== 'ENOENT') throw error; }
    output[key] = {url,download:Boolean(value.download || (key === 'preview' || key === 'lossless'))};
  }
  return {kind:record.kind,state:record.state,name:path.basename(record.input),mode:record.options.mode,
    media:record.media, outputs:output,boxes:record.boxes || [],error:record.error,
    seconds:record.elapsed_seconds,rss:record.peak_rss_mib,pngBytes:record.png_bytes,
    device:record.device_info,peakVram:record.peak_vram_mib};
}

function projectFor(id) {
  const row = queue.get(id);
  if (!row) throw new Error('任务尚未打开');
  return row;
}

function handlers() {
  ipcMain.handle('hanis:ready', () => ({directory:nextDirectory,platform:process.platform}));
  ipcMain.handle('hanis:pick', async () => {
    const result = await dialog.showOpenDialog(window,{
      title:'选择图片或视频',properties:['openFile','multiSelections'],
      filters:[{name:'图片和视频',extensions:[...imageExtensions,...videoExtensions]}],
    });
    return result.filePaths.map(authoriseFile);
  });
  ipcMain.handle('hanis:dropped', (_, files) => files.map(authoriseFile));
  ipcMain.handle('hanis:output', async () => {
    const selected = await chooseDirectory('选择 HANIS 输出目录');
    if (selected) nextDirectory = fs.realpathSync(selected);
    return nextDirectory;
  });
  ipcMain.handle('hanis:cache', async () => {
    const selected = await chooseDirectory('选择旧批次目录或单图缓存');
    if (!selected) return null;
    const root = fs.realpathSync(selected);
    folders.add(root);
    return root;
  });
  ipcMain.handle('hanis:run', (_, filenames, settings) => {
    const mode = ['v2','hplus','regional'].includes(settings.mode) ? settings.mode : 'v2';
    const device = ['auto','cuda','mps','cpu'].includes(settings.device) ? settings.device : 'auto';
    const cache = folders.has(settings.cache) ? settings.cache : null;
    return filenames.map(filename => {
      if (!picked.has(filename)) throw new Error('请先选择本地素材');
      const {name,ext,base} = path.parse(filename);
      const project = path.join(nextDirectory, name.replace(/[\\/:*?"<>|]/g,'_').slice(0,55) + '-' + randomUUID().slice(0,8));
      fs.mkdirSync(project,{recursive:true});
      const video = videoExtensions.includes(ext.slice(1).toLowerCase());
      const args = ['--device',device,'run','--input',filename,'--project',project,'--mode',mode];
      if (video && settings.lowMemory) args.push('--low-memory');
      if (video && settings.lossless) args.push('--lossless');
      if (video && settings.deflicker === true) args.push('--deflicker');
      if (!video && cache) {
        const dir = fs.existsSync(path.join(cache,'result.json')) ? cache : path.join(cache,name);
        args.push('--reuse-cache',dir);
      }
      return enqueue({project,name:base,kind:video?'video':'photo'},args);
    });
  });
  ipcMain.handle('hanis:open', async () => {
    const selected = await chooseDirectory('打开已有 HANIS 任务');
    if (!selected) return null;
    const project = fs.realpathSync(selected);
    const info = jobView(project);
    const found = [...queue.values()].find(row => row.project === project);
    if (found) return found.id;
    const id = randomUUID();
    queue.set(id,{id,project,name:info.name,state:info.state==='running'?'cancelled':info.state,
      kind:info.kind,progress:{}});
    status();
    return id;
  });
  ipcMain.handle('hanis:inspect', (_, id) => {
    const row = projectFor(id);
    return fs.existsSync(path.join(row.project,'job.json')) ? jobView(row.project) : null;
  });
  ipcMain.handle('hanis:operate', async (_, id, action, value) => {
    const row = projectFor(id);
    if (action === 'cancel') {
      if (row.state === 'waiting') row.state = 'cancelled';
      if (row.state === 'running') {
        fs.writeFileSync(path.join(row.project,'.cancel'),'');
        row.progress = {stage:'等待当前帧结束'};
      }
      status();
      return;
    }
    if (action === 'folder') return shell.openPath(row.project);
    if (!['resume','assemble','refine'].includes(action)) throw new Error('未知任务操作');
    if (!fs.existsSync(path.join(row.project,'job.json'))) throw new Error('请选择一个已建立的任务');
    if ([...queue.values()].some(job => job.project === row.project && ['waiting','running'].includes(job.state))) {
      throw new Error('任务已在队列中');
    }
    const args = [action,'--project',row.project];
    if (action === 'assemble') {
      if (value === true || value?.lossless === true) args.push('--lossless');
      if (value?.deflicker === true) args.push('--deflicker');
    }
    if (action === 'refine') {
      if (!Array.isArray(value) || value.length > 50) throw new Error('区域配置无效');
      const file = path.join(row.project,'.regions-' + randomUUID() + '.json');
      fs.writeFileSync(file,JSON.stringify(value),{flag:'wx'});
      args.push('--regions',file);
    }
    row.args = args;
    row.error = null;
    row.state = 'waiting';
    status();
    runNext();
  });
  ipcMain.handle('hanis:save', async (_, id, key) => {
    const row = projectFor(id);
    const raw = JSON.parse(fs.readFileSync(projectFile(row.project,'job.json'),'utf8'));
    const item = raw.outputs[key];
    const relative = item?.download ?? (['preview','lossless'].includes(key) ? item?.path : null);
    if (!relative) throw new Error('没有可保存的深度成品');
    const from = projectFile(row.project,relative);
    const result = await dialog.showSaveDialog(window,{
      defaultPath:path.parse(row.name).name+'-'+path.basename(from),
    });
    if (result.filePath) await fs.promises.copyFile(from,result.filePath);
    return Boolean(result.filePath);
  });
}

function createWindow() {
  window = new BrowserWindow({width:1390,height:920,minWidth:760,minHeight:570,
    backgroundColor:'#111920', title:'HANIS Depth',
    webPreferences:{preload:path.join(__dirname,'preload.cjs'),nodeIntegration:false,
      contextIsolation:true,sandbox:true,webSecurity:true}});
  window.webContents.setWindowOpenHandler(() => ({action:'deny'}));
  window.webContents.on('will-navigate', event => event.preventDefault());
  window.loadFile('index.html');
}

app.whenReady().then(() => {
  nextDirectory = path.join(app.getPath('documents'),'HANIS');
  protocol.handle('hanis', request => media.response(request));
  session.defaultSession.setPermissionRequestHandler((_, __, callback) => callback(false));
  handlers();
  createWindow();
  app.on('activate', () => { if (!BrowserWindow.getAllWindows().length) createWindow(); });
  if (!runtime().bundled && process.argv.includes('--smoke-e2e')) {
    require('./test/smoke.cjs')(window,{authoriseFile,enqueue,queue});
  }
});

app.on('window-all-closed', () => {
  if (active) fs.writeFileSync(path.join(active.row.project,'.cancel'),'');
  app.quit();
});

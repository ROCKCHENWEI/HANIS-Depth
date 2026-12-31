/*
 * [INPUT]: 已签章的桌面可执行文件与测试视频或现有 PNG 项目。
 * [OUTPUT]: 核对安装界面启动工作进程、发布成品与联动逐帧。
 * [POS]: 离线安装包的手动端到端验收。测试脚本随源码保存。
 * [PROTOCOL]: Update this header on change, then check AGENTS.md
 */

const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { once } = require('node:events');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');

async function waitFor(check, timeout) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    const result = await check();
    if (result) return result;
    await delay(200);
  }
  throw new Error('等待安装包验收结果超时');
}

async function connect(url) {
  const socket = new WebSocket(url);
  await once(socket,'open');
  let sequence = 0;
  const pending = new Map();
  socket.addEventListener('message', event => {
    const reply = JSON.parse(event.data);
    const resolve = pending.get(reply.id);
    if (!resolve) return;
    pending.delete(reply.id);
    resolve(reply);
  });
  return {
    close:() => socket.close(),
    evaluate:async expression => {
      const id = ++sequence;
      const message = new Promise(resolve => pending.set(id,resolve));
      socket.send(JSON.stringify({id,method:'Runtime.evaluate',params:{expression,returnByValue:true}}));
      const {result,error} = await message;
      if (error || result.exceptionDetails) {
        throw new Error(error?.message || result.exceptionDetails.exception?.description || result.exceptionDetails.text);
      }
      return result.result.value;
    },
  };
}

async function main() {
  const args = process.argv.slice(2);
  const existing = args[0] === '--export-existing';
  if (existing) args.shift();
  if (args.length !== (existing ? 2 : 3)) {
    throw new Error('packaged-worker.cjs EXECUTABLE SHORT_VIDEO OUTPUT | --export-existing EXECUTABLE PROJECT');
  }
  const [binary,source,output] = args.map(value => path.resolve(value));
  if (!existing) await fs.mkdir(output);
  const profile = await fs.mkdtemp(path.join(os.tmpdir(),'hanis-packaged-worker-'));
  const child = spawn(binary,['--inspect=127.0.0.1:0','--remote-debugging-address=127.0.0.1',
    '--remote-debugging-port=0','--user-data-dir='+profile],{stdio:['ignore','ignore','pipe']});
  let mainProcess, renderer, lines = '';
  child.stderr.on('data', bytes => { lines = (lines + bytes).slice(-4000); });
  try {
    const inspectorUrl = await waitFor(() => {
      if (child.exitCode !== null || child.signalCode) {
        throw new Error(`安装版退出 ${child.exitCode ?? child.signalCode}\n${lines}`);
      }
      return lines.match(/Debugger listening on (ws:\/\/127\.0\.0\.1:[^\s]+)/)?.[1];
    },30000);
    mainProcess = await connect(inspectorUrl);
    const runtime = await waitFor(() => mainProcess.evaluate(`(() => {
      const entry = process.mainModule;
      if (!entry?.require('electron').app.isReady()) return null;
      const app = entry.require('electron').app;
      return entry.require('./runtime.cjs').resolveRuntime({appDirectory:app.getAppPath(),
        resources:process.resourcesPath,platform:process.platform,isPackaged:app.isPackaged});
    })()`),10000);
    assert.equal(runtime.bundled,true);
    assert(runtime.python.includes(path.sep+'runtime'+path.sep));
    await mainProcess.evaluate(`(() => {
      process.mainModule.require('electron').dialog.showOpenDialog = async (_,options) =>
        ({filePaths:[options.properties.includes('openDirectory') ? ${JSON.stringify(existing ? source : output)} : ${JSON.stringify(source)}]});
    })()`);
    const port = await waitFor(async () => {
      try { return (await fs.readFile(path.join(profile,'DevToolsActivePort'),'utf8')).split('\n')[0]; }
      catch (error) { if (error.code !== 'ENOENT') throw error; return null; }
    },10000);
    const target = await waitFor(async () => {
      const pages = await fetch('http://127.0.0.1:'+port+'/json/list').then(response => response.json());
      return pages.find(page => page.type === 'page' && page.url.endsWith('index.html'));
    },10000);
    renderer = await connect(target.webSocketDebuggerUrl);
    await waitFor(() => renderer.evaluate("Boolean(document.querySelector('#output-path')?.textContent)"),10000);
    if (existing) {
      await renderer.evaluate("document.querySelector('#open').click()");
      await waitFor(() => renderer.evaluate("Boolean(document.querySelector('#queue button'))"),4000);
      await renderer.evaluate("document.querySelector('#queue button').click()");
      await waitFor(() => renderer.evaluate("!document.querySelector('#video-export').hidden"),4000);
      assert.equal(await renderer.evaluate("document.querySelector('#export-deflicker').checked"),false);
      await renderer.evaluate("document.querySelector('#export-deflicker').click();document.querySelector('#assemble').click()");
    } else {
      await renderer.evaluate("document.querySelector('#output').click()");
      await waitFor(() => renderer.evaluate(`document.querySelector('#output-path').textContent===${JSON.stringify(output)}`),4000);
      await renderer.evaluate("document.querySelector('#pick').click()");
      await waitFor(() => renderer.evaluate("!document.querySelector('#run').disabled"),4000);
      await renderer.evaluate("document.querySelector('#lossless').checked=true;document.querySelector('#run').click()");
    }
    const record = await waitFor(async () => {
      const state = await renderer.evaluate("document.querySelector('#queue button small')?.textContent");
      if (state === '失败') throw new Error(await renderer.evaluate("document.querySelector('#notice').textContent"));
      if (state !== '已完成') return null;
      const root = existing ? source : path.join(output,(await fs.readdir(output))[0]);
      const job = JSON.parse(await fs.readFile(path.join(root,'job.json'),'utf8'));
      return existing && !job.outputs.baseline ? null : {root,job};
    },480000);
    const {root,job} = record;
    assert.equal(job.state,'done');
    assert.equal(job.kind,'video');
    assert.equal(job.outputs.frames.count,job.media.frames);
    for (const kind of ['preview','lossless']) await fs.access(path.join(root,job.outputs[kind].path));
    const decoded = await waitFor(() => renderer.evaluate(`(() => {
      const videos=[...document.querySelectorAll('#media video')];
      return videos.length===2 && videos.every(v=>v.readyState>=2) &&
        videos.map(v=>[v.videoWidth,v.videoHeight]);
    })()`),10000);
    assert.deepEqual(decoded[1],job.media.size);
    if (existing) {
      assert.deepEqual(decoded[0],job.media.size);
      assert.deepEqual(await renderer.evaluate("[...document.querySelectorAll('#media figcaption')].map(x=>x.textContent)"),['深度原版','轻量去闪']);
      await renderer.evaluate("document.querySelector('#next').click()");
      const times = await waitFor(() => renderer.evaluate(`(() => {
        const videos=[...document.querySelectorAll('#media video')];
        return videos.every(v=>!v.seeking&&v.currentTime>.01)&&videos.map(v=>v.currentTime);
      })()`),10000);
      assert(Math.abs(times[0]-times[1])<1e-6);
    }
    console.log(JSON.stringify({worker:runtime.python,root,media:job.media,elapsed:job.elapsed_seconds,
      inference:job.inference_seconds,output:job.outputs}));
  } finally {
    renderer?.close();
    mainProcess?.close();
    if (child.exitCode === null && !child.signalCode) {
      child.kill();
      await Promise.race([once(child,'exit'),delay(3000)]);
    }
    await fs.rm(profile,{recursive:true,force:true});
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });

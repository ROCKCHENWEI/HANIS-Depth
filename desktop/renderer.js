/*
 * [INPUT]: 队列、模型诊断与本地媒体 URL。
 * [OUTPUT]: 联动图像视口、视频对照和 PNG 导出开关。
 * [POS]: 桌面工作台的交互逻辑，文件操作交由主进程。
 * [PROTOCOL]: Update this header on change, then check AGENTS.md
 */
'use strict';
const api = window.hanis;
const by = id => document.getElementById(id);
const stateLabels = {waiting:'排队',running:'运行中',done:'已完成',failed:'失败',cancelled:'可续算'};
const labels = {original:'原图',v2:'V2 · 场景层次',hplus:'H+ · 局部轮廓',regional:'区域融合',
  legacy100:'现有融合 100%',legacy140:'现有融合 140%',preview:'Cividis 深度视频',lossless:'16 位无损视频'};
let picked = [], cache = null, queue = [], activeId = null, rendered = '', view, boxes = [];
let zoom = 1, x = 0, y = 0, gesture, videos = [], frameRate = 25, connection = 0;

function notice(message) {
  by('notice').hidden = !message;
  by('notice').textContent = message || '';
}
function safe(action) {
  return async (...args) => {
    try { notice(''); return await action(...args); }
    catch (error) { notice(error.message.replace(/^Error invoking remote method .*?: Error: /, '')); }
  };
}
function addFiles(files) {
  if (!files.length) return;
  picked = files;
  by('picked').textContent = picked.length === 1 ? picked[0].name : picked.length + ' 个素材';
  by('run').disabled = false;
}

function button(text, action) {
  const node = document.createElement('button');
  node.type = 'button';
  node.textContent = text;
  node.onclick = safe(action);
  return node;
}
function text(element, value) {
  const node = document.createElement(element);
  node.textContent = value;
  return node;
}
function queueView() {
  by('queue').replaceChildren(...queue.map(row => {
    const item = document.createElement('li');
    const control = button('', () => select(row.id));
    control.dataset.id = row.id;
    control.setAttribute('aria-current', row.id === activeId ? 'true' : 'false');
    const stage = row.state === 'running' ? row.progress.stage : '';
    control.append(text('strong',row.name),text('small',stage || stateLabels[row.state] || row.state));
    if (row.state === 'running' && row.progress.total > 0) {
      const meter = document.createElement('progress');
      meter.max = row.progress.total;
      meter.value = row.progress.done;
      control.append(meter);
    }
    item.append(control);
    return item;
  }));
}
function updateHead(row, data) {
  by('empty').hidden = true;
  by('detail').hidden = false;
  by('title').textContent = row.name;
  const phase = row.state === 'running' && row.progress.stage;
  const frame = phase && row.progress.total ? row.progress.done + ' / ' + row.progress.total : null;
  const eta = phase && row.progress.eta > 0 ? '本阶段约 ' + Math.max(1,Math.ceil(row.progress.eta / 60)) + ' 分钟' : null;
  const meta = data?.media;
  const info = [phase || stateLabels[row.state],frame,eta,meta?.size?.join(' × '),meta?.rate && meta.rate+' fps',
                data?.device?.gpu,data?.peakVram && data.peakVram.toFixed(0)+' MiB CUDA 峰值',
                data?.seconds && data.seconds.toFixed(1)+' 秒',data?.rss && data.rss.toFixed(0)+' MiB'];
  by('summary').textContent = info.filter(Boolean).join(' · ');
  by('cancel').hidden = !['running','waiting'].includes(row.state);
  by('resume').hidden = !['failed','cancelled'].includes(row.state) || !data;
  by('refine').disabled = row.state === 'running' || row.state === 'waiting';
  by('assemble').disabled = by('refine').disabled;
}
async function select(id) {
  const row = queue.find(item => item.id === id);
  if (!row) return;
  const revision = ++connection;
  activeId = id;
  queueView();
  updateHead(row, rendered.startsWith(id + ':') ? view : null);
  const key = id + ':' + row.state;
  if (key === rendered) return;
  const data = await api.inspect(id);
  if (revision !== connection) return;
  rendered = key;
  view = data;
  updateHead(row,data);
  notice(row.error || data?.error);
  showMedia(data);
}
api.observe(rows => {
  queue = rows;
  queueView();
  if (activeId) safe(select)(activeId);
});

function showMedia(data) {
  for (const video of videos) video.pause();
  videos = [];
  boxes = (data?.boxes || []).map(box => ({...box,box:[...box.box]}));
  gesture = null;
  const photo = data?.kind === 'photo' && data.outputs.original;
  const video = data?.kind === 'video';
  const movie = video && data.outputs.preview?.url;
  by('photo-bar').hidden = !photo;
  by('regions').hidden = data?.mode !== 'regional' || !photo;
  by('transport').hidden = !movie;
  by('video-export').hidden = !(video && data.outputs.frames);
  by('export-deflicker').checked = Boolean(movie && data.outputs.baseline);
  by('diagnostics').hidden = true;
  by('media').replaceChildren();
  by('downloads').replaceChildren();
  if (photo) showPhoto(data);
  if (movie) showMovie(data);
  if (!data) return;
  for (const [key,item] of Object.entries(data.outputs)) {
    if (item.download && item.url) by('downloads').append(button('保存 ' + labels[key], () => api.save(activeId,key)));
  }
  if (video && data.outputs.frames) by('downloads').append(text('small',data.outputs.frames.count+' 张 · 原尺寸 16 位 PNG'
    +(data.pngBytes?' · '+(data.pngBytes/1024**2).toFixed(0)+' MiB':'')));
}
function showPhoto(data) {
  by('legend').src = data.outputs.legend.url;
  by('region-type').value = '';
  const order = ['original','regional','v2','hplus','legacy100','legacy140'];
  for (const key of order) {
    const item = data.outputs[key];
    if (!item?.url) continue;
    const figure = document.createElement('figure');
    const frame = document.createElement('div');
    frame.className = 'pane photo';
    frame.style.aspectRatio = data.media.size.join(' / ');
    frame.dataset.key = key;
    const layer = document.createElement('div');
    layer.className = 'layer';
    const image = document.createElement('img');
    image.alt = labels[key];
    image.src = item.url;
    layer.append(image);
    frame.append(layer);
    figure.append(text('figcaption',labels[key]),frame);
    by('media').append(figure);
    frame.onpointerdown = e => pointerDown(e,frame);
    frame.onpointermove = e => pointerMove(e,frame);
    frame.onpointerup = e => pointerUp(e,frame);
    frame.onlostpointercapture = () => { gesture = null; redrawBoxes(); };
  }
  const diag = by('diagnostics');
  const lines = [];
  const a = data.media.alignment;
  if (a) {
    const status = {passed:'通过',diagnostic:'诊断候选',unavailable:'无共同标尺候选'};
    lines.push(text('p','H+ 全局对齐 · '+status[a.state]+(typeof a.p50 === 'number' ?
      ` · P50 ${a.p50.toFixed(1)} · P90 ${a.p90.toFixed(1)}` : '')));
  }
  for (const region of data.media.regions || []) {
    if (region.kind === 'edge') {
      lines.push(text('p',`H+ 局部通过 ${region.accepted} 条剖面 · 合成后回退 ${region.postcheck_rejected||0} 条`));
    } else {
      const quantiles = region.regional?.quantiles?.map(value => value.toFixed(1)).join(' / ');
      lines.push(text('p',region.label+' · '+(quantiles ? 'P10／P50／P90 '+quantiles : '无取样')));
    }
  }
  if (data.media.v2_size && data.media.v2_size.join() !== data.media.size.join()) {
    lines.push(text('p','V2 实际推理尺寸 '+data.media.v2_size.join(' × ')+' · 导出保持原图尺寸'));
  }
  diag.replaceChildren(...lines);
  diag.hidden = !lines.length;
  reset();
  redrawBoxes();
}
function syncPhoto() {
  const limit = (zoom - 1) / 2;
  x = Math.max(-limit,Math.min(limit,x));
  y = Math.max(-limit,Math.min(limit,y));
  for (const layer of by('media').querySelectorAll('.layer')) {
    layer.style.transform = `translate(${x*100}%, ${y*100}%) scale(${zoom})`;
  }
  by('zoom').value = zoom;
}
function reset() {
  zoom = 1;
  x = y = 0;
  syncPhoto();
}
function relative(event, frame) {
  const image = frame.querySelector('img').getBoundingClientRect();
  return [Math.max(0,Math.min(1,(event.clientX-image.left)/image.width)),
          Math.max(0,Math.min(1,(event.clientY-image.top)/image.height))];
}
function ordered(a,b) {
  return [Math.min(a[0],b[0]),Math.min(a[1],b[1]),Math.max(a[0],b[0]),Math.max(a[1],b[1])];
}
function pointerDown(event, frame) {
  if (event.button !== 0) return;
  const mode = by('region-type').value;
  if (mode && frame.dataset.key === 'original') {
    const start = relative(event,frame);
    gesture = {id:event.pointerId,mode,start,end:start};
  } else if (zoom > 1) gesture = {id:event.pointerId,last:[event.clientX,event.clientY]};
  else return;
  frame.setPointerCapture(event.pointerId);
}
function pointerMove(event, frame) {
  if (gesture?.id !== event.pointerId) return;
  if (gesture.mode) {
    gesture.end = relative(event,frame);
    redrawBoxes();
  } else {
    x += (event.clientX-gesture.last[0])/frame.clientWidth;
    y += (event.clientY-gesture.last[1])/frame.clientHeight;
    gesture.last = [event.clientX,event.clientY];
    syncPhoto();
  }
}
function pointerUp(event, frame) {
  if (gesture?.id !== event.pointerId || !gesture.mode) return;
  const rect = ordered(gesture.start,relative(event,frame));
  if (rect[2]-rect[0] >= .005 && rect[3]-rect[1] >= .005 && boxes.length < 50) {
    boxes.push({kind:gesture.mode,box:rect});
  }
  gesture = null;
  redrawBoxes();
}
function redrawBoxes() {
  for (const layer of document.querySelectorAll('.pane.photo .layer')) {
    for (const node of layer.querySelectorAll('.box')) node.remove();
    const items = gesture?.mode ? [...boxes,{kind:gesture.mode,box:ordered(gesture.start,gesture.end)}] : boxes;
    for (const item of items) {
      const box = document.createElement('span');
      box.className = 'box ' + item.kind;
      const [x0,y0,x1,y1] = item.box;
      Object.assign(box.style,{left:x0*100+'%',top:y0*100+'%',width:(x1-x0)*100+'%',height:(y1-y0)*100+'%'});
      layer.append(box);
    }
  }
  by('region-status').textContent = boxes.length ? boxes.length+' 个区域' : '可在原图上框选';
}

function showMovie(data) {
  frameRate = data.media.rate;
  by('seek').max = data.media.frames - 1;
  const views = data.outputs.baseline?.url ? [['baseline','深度原版'],['preview','轻量去闪']]
    : [['original','原视频'],['preview','深度视频']];
  for (const [key,name] of views) {
    if (!data.outputs[key]?.url) continue;
    const figure = document.createElement('figure');
    const pane = document.createElement('div');
    pane.className = 'pane';
    pane.style.aspectRatio = data.media.size.join(' / ');
    const video = document.createElement('video');
    video.src = data.outputs[key].url;
    video.preload = 'auto';
    video.muted = true;
    video.playsInline = true;
    video.addEventListener('error',() => notice('视频无法解码，原文件可从结果目录打开'));
    videos.push(video);
    pane.append(video);
    figure.append(text('figcaption',name),pane);
    by('media').append(figure);
  }
  const master = videos[0];
  const onFrame = (_, info) => {
    if (videos[0] !== master) return;
    const frame = Math.round(info.mediaTime * frameRate);
    updateFrame(frame);
    for (const side of videos.slice(1)) {
      if (!master.paused && Math.abs(side.currentTime - master.currentTime) > 1 / frameRate) {
        side.currentTime = master.currentTime;
      }
    }
    master.requestVideoFrameCallback(onFrame);
  };
  master.requestVideoFrameCallback(onFrame);
  master.onended = pause;
  master.onpause = () => { by('play').textContent = '播放'; };
  drawFrame(0);
}
function updateFrame(index) {
  by('seek').value = index;
  by('frame').value = (index+1)+' / '+(Number(by('seek').max)+1);
}
function pause() {
  for (const video of videos) video.pause();
}
function drawFrame(index) {
  pause();
  const frame = Math.max(0,Math.min(Number(by('seek').max),index));
  for (const video of videos) video.currentTime = (frame + .08) / frameRate;
  updateFrame(frame);
}
by('play').onclick = safe(async () => {
  const master = videos[0];
  if (!master) return;
  if (!master.paused) return pause();
  await Promise.all(videos.map(video => video.play()));
  by('play').textContent = '暂停';
});
by('seek').oninput = event => drawFrame(Number(event.target.value));
by('prev').onclick = () => drawFrame(Number(by('seek').value)-1);
by('next').onclick = () => drawFrame(Number(by('seek').value)+1);
by('zoom').oninput = event => { zoom = Number(event.target.value); syncPhoto(); };
by('reset').onclick = reset;
by('region-type').onchange = () => {
  document.querySelector('.pane[data-key=original]')?.classList.toggle('draw',Boolean(by('region-type').value));
};
by('regions-clear').onclick = () => { boxes = []; redrawBoxes(); };
by('refine').onclick = safe(() => api.operate(activeId,'refine',boxes));
by('assemble').onclick = safe(() => api.operate(activeId,'assemble',{
  lossless:by('lossless').checked, deflicker:by('export-deflicker').checked,
}));
by('cancel').onclick = safe(() => api.operate(activeId,'cancel'));
by('resume').onclick = safe(() => api.operate(activeId,'resume'));
by('folder').onclick = safe(() => api.operate(activeId,'folder'));
by('open').onclick = safe(async () => { const id = await api.open(); if (id) await select(id); });
by('pick').onclick = safe(async () => addFiles(await api.pick()));
by('output').onclick = safe(async () => { by('output-path').textContent = await api.output(); });
by('cache').onclick = safe(async () => {
  cache = await api.cache();
  by('cache-path').hidden = !cache;
  by('cache-path').textContent = cache || '';
});
by('run').onclick = safe(async () => {
  const ids = await api.run(picked.map(file => file.path),{mode:by('model').value,cache,
    device:by('device').value,lowMemory:by('low').checked,lossless:by('lossless').checked,
    deflicker:by('deflicker').checked});
  if (ids.length) await select(ids[0]);
});
window.addEventListener('dragover',event => { event.preventDefault(); if (event.dataTransfer.types.includes('Files')) by('drop').classList.add('active'); });
window.addEventListener('dragleave',event => { if (!event.relatedTarget) by('drop').classList.remove('active'); });
window.addEventListener('drop',safe(async event => {
  event.preventDefault();
  by('drop').classList.remove('active');
  addFiles(await api.drop([...event.dataTransfer.files]));
}));
safe(async () => {
  const details = await api.ready();
  by('output-path').textContent = details.directory;
  if (details.platform !== 'darwin') by('device').querySelector('[value=mps]').remove();
  else by('device').querySelector('[value=cuda]').remove();
})();

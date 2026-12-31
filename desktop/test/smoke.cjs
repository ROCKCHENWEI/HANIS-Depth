/*
 * [INPUT]: 已经完成并校验过的本机图片或视频任务。
 * [OUTPUT]: Electron 实窗打开、联动、逐帧和媒体尺寸的验收记录。
 * [POS]: 开发态测试入口，通过正常渲染进程界面检查行为。
 * [PROTOCOL]: Update this header on change, then check AGENTS.md
 */

const { app } = require('electron');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const { setTimeout: delay } = require('node:timers/promises');

async function wait(window, script) {
  const stop = Date.now() + 10000;
  while (Date.now() < stop) {
    const value = await window.webContents.executeJavaScript(script);
    if (value) return value;
    await delay(60);
  }
  throw new Error('桌面验收等待超时');
}

module.exports = (window,{queue}) => {
  window.webContents.once('did-finish-load', async () => {
    try {
      const root = fs.realpathSync(process.env.HANIS_SMOKE_PROJECT);
      const data = JSON.parse(fs.readFileSync(path.join(root,'job.json')));
      const id = 'test-job';
      const row = {id,project:root,name:path.basename(data.input),kind:data.kind,state:'done',progress:{}};
      queue.set(id,row);
      window.webContents.send('hanis:queue',[row]);
      await wait(window, "Boolean(document.querySelector('#queue button'))");
      await window.webContents.executeJavaScript("document.querySelector('#queue button').click()");
      if (data.kind === 'photo') {
        const dimensions = await wait(window, `(() => {
          const photos=[...document.querySelectorAll('#media img')];
          return photos.length>=3 && photos.every(img=>img.complete&&img.naturalWidth>0)
            && photos.map(img=>[img.naturalWidth,img.naturalHeight]);
        })()`);
        assert(dimensions.every(size => size.join() === data.media.size.join()));
        await window.webContents.executeJavaScript(
          "Promise.all([...document.querySelectorAll('#media img')].map(img=>img.decode())).then(()=>true)");
        const state = await window.webContents.executeJavaScript(`(() => {
          const zoom = document.querySelector('#zoom');
          zoom.value=3; zoom.dispatchEvent(new Event('input'));
          const photo = document.querySelector('.pane[data-key=original]');
          const rect=photo.getBoundingClientRect();
          const kind=document.querySelector('#region-type');
          kind.value='preserve';kind.dispatchEvent(new Event('change'));
          return {transforms:[...document.querySelectorAll('.layer')].map(i=>i.style.transform),
            start:[Math.round(rect.left+rect.width*.3),Math.round(rect.top+rect.height*.35)]};
        })()`);
        assert(state.transforms.every(value => value === 'translate(0%, 0%) scale(3)'));
        const [x,y] = state.start;
        window.webContents.sendInputEvent({type:'mouseDown',x,y,button:'left',clickCount:1});
        window.webContents.sendInputEvent({type:'mouseMove',x:x+85,y:y+65,button:'left'});
        window.webContents.sendInputEvent({type:'mouseUp',x:x+85,y:y+65,button:'left',clickCount:1});
        await wait(window,"document.querySelectorAll('.box').length >= 3");
        console.log(JSON.stringify({case:'photo',dimensions,zoom:true,region:true}));
      } else {
        const dimensions = await wait(window,`(() => {
          const videos=[...document.querySelectorAll('#media video')];
          return videos.length===2 && videos.every(video=>video.readyState>=2)
            && videos.map(video=>[video.videoWidth,video.videoHeight]);
        })()`);
        assert.equal(dimensions[1].join(),data.media.size.join());
        await window.webContents.executeJavaScript("document.querySelector('#next').click()");
        const times = await wait(window,`(() => {
          const videos=[...document.querySelectorAll('#media video')];
          return videos.length===2 && videos.every(video=>!video.seeking&&video.currentTime>.02)
            && videos.map(video=>video.currentTime);
        })()`);
        assert(Math.abs(times[0]-times[1]) < 1e-6);
        console.log(JSON.stringify({case:'video',dimensions,times}));
      }
      const shot = process.env.HANIS_SMOKE_SCREENSHOT;
      if (shot) {
        await window.webContents.executeJavaScript(
          "new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true))))");
        fs.writeFileSync(shot,(await window.webContents.capturePage()).toPNG());
      }
      app.exit(0);
    } catch(error) {
      console.error(error);
      app.exit(1);
    }
  });
};

/*
 * [INPUT]: 原件目录、字节范围和用于模拟缓存路径的测试数据。
 * [OUTPUT]: 核验媒体拖动所用的范围请求及目录边界。
 * [POS]: 桌面协议的无界面回归测试。
 * [PROTOCOL]: Update this header on change, then check AGENTS.md
 */

const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { bytes, Media, projectFile } = require('../media.cjs');

test('reads fixed, suffix and invalid byte ranges', () => {
  assert.deepEqual(bytes('bytes=7-13',10),{start:7,end:9,status:206});
  assert.deepEqual(bytes('bytes=-2',10),{start:8,end:9,status:206});
  assert.equal(bytes('bytes=10-',10),null);
  assert.equal(bytes('bytes=0-1,4-6',10),null);
});

test('serves selected media and rejects files outside a project', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(),'hanis-media-'));
  try {
    const project = path.join(root,'project');
    fs.mkdirSync(project);
    const file = path.join(project,'hello.png');
    fs.writeFileSync(file,'abcdef');
    const outside = path.join(root,'outside.png');
    fs.writeFileSync(outside,'outside');
    assert.throws(() => projectFile(project,'../outside.png'),/不在/);
    const allowed = projectFile(project,'hello.png');
    const loader = new Media();
    const response = loader.response(new Request(loader.url(allowed),
      {headers:{range:'bytes=1-3'}}));
    assert.equal(response.status,206);
    assert.equal(await response.text(),'bcd');
    assert.equal(loader.response(new Request('hanis://media/forged')).status,404);
  } finally {
    fs.rmSync(root,{recursive:true,force:true});
  }
});

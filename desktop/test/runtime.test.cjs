/*
 * [INPUT]: 安装包与开发目录的路径、Electron 标志和运行时文件。
 * [OUTPUT]: 校验工作进程选择及缺少打包文件时的报错。
 * [POS]: 模拟实际复制 Electron.app 之后的安装布局。
 * [PROTOCOL]: Update this header on change, then check AGENTS.md
 */

const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { test } = require('node:test');
const { resolveRuntime, verifyRuntime } = require('../runtime.cjs');

test('installed layout uses its bundled Python even when Electron reports development mode', () => {
  const resources = path.join(os.tmpdir(), 'HANIS Depth.app', 'Contents', 'Resources');
  const result = resolveRuntime({
    appDirectory:path.join(resources, 'app'), resources, platform:'darwin', isPackaged:false,
    pythonOverride:'/path/to/a/development/python',
  });
  assert.equal(result.bundled, true);
  assert.equal(result.python, path.join(resources,'runtime','bin','python3'));
  assert.equal(result.script, path.join(resources,'engine','web','hanis.py'));
  assert.equal(result.weights, path.join(resources,'models'));
});

test('an installed package with missing resources reports an installation error', () => {
  const resources = fs.mkdtempSync(path.join(os.tmpdir(),'hanis-worker-'));
  try {
    const result = resolveRuntime({
      appDirectory:path.join(resources,'app'), resources, platform:'win32', isPackaged:false,
    });
    assert.equal(result.python,path.join(resources,'runtime','python.exe'));
    fs.mkdirSync(path.dirname(result.python),{recursive:true});
    fs.writeFileSync(result.python,'fixture');
    assert.throws(() => verifyRuntime(result),/安装包缺少.*hanis\.py/);
  } finally {
    fs.rmSync(resources,{recursive:true,force:true});
  }
});

test('developer workspaces retain their explicit Python override', () => {
  const repository = path.join(os.tmpdir(),'hanis-source');
  const result = resolveRuntime({appDirectory:path.join(repository,'desktop'),
    resources:path.join(repository,'desktop','node_modules','electron','dist','resources'),
    platform:'darwin',isPackaged:false,pythonOverride:'/path/to/development/python'});
  assert.equal(result.bundled,false);
  assert.equal(result.imports,path.join(repository,'vendor','depth-pro-2','src'));
  assert.equal(result.python,'/path/to/development/python');
  assert.equal(result.script,path.join(repository,'web','hanis.py'));
});

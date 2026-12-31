/*
 * [INPUT]: Electron 入口位置、资源目录、平台和开发目录中的上游子模块。
 * [OUTPUT]: 工作进程入口、离线权重目录和缺件诊断。
 * [POS]: 识别真实安装布局。桌面队列和原生包共享此约定。
 * [PROTOCOL]: Update this header on change, then check AGENTS.md
 */

const fs = require('node:fs');
const path = require('node:path');

function resolveRuntime({appDirectory, resources, platform, isPackaged, pythonOverride}) {
  const bundled = isPackaged || path.relative(path.join(resources,'app'),appDirectory) === '';
  if (bundled) {
    return {
      bundled, python:path.join(resources,'runtime',...(platform === 'win32' ? ['python.exe'] : ['bin','python3'])),
      script:path.join(resources,'engine','web','hanis.py'), weights:path.join(resources,'models'),
      imports:path.join(resources,'engine','src'),
    };
  }
  const root = path.resolve(appDirectory,'..');
  return {
    bundled, python:pythonOverride || path.join(root,'.venv',
      ...(platform === 'win32' ? ['Scripts','python.exe'] : ['bin','python'])),
    script:path.join(root,'web','hanis.py'), weights:null, imports:path.join(root,'vendor','depth-pro-2','src'),
  };
}

function verifyRuntime(runtime) {
  const files = [runtime.python,runtime.script];
  if (runtime.bundled) files.push(path.join(runtime.weights,'manifest.json'));
  for (const file of files) {
    if (!fs.statSync(file,{throwIfNoEntry:false})?.isFile()) {
      const location = runtime.bundled ? '安装包缺少' : '开发环境缺少';
      throw new Error(location + '工作进程文件 ' + file);
    }
  }
  return runtime;
}

module.exports = { resolveRuntime, verifyRuntime };

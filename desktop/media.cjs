/*
 * [INPUT]: 由本机选择器或已打开任务授权的媒体文件。
 * [OUTPUT]: Electron 自定义协议地址、HTTP 字节范围与本地导出路径。
 * [POS]: 渲染进程使用媒体令牌，从主进程读取任务文件。
 * [PROTOCOL]: Update this header on change, then check AGENTS.md
 */

const { randomUUID } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { Readable } = require('node:stream');

const mime = new Map(Object.entries({
  '.jpg':'image/jpeg', '.jpeg':'image/jpeg', '.png':'image/png', '.webp':'image/webp',
  '.mp4':'video/mp4', '.mov':'video/quicktime',
}));

function inside(root, file) {
  const relative = path.relative(root, file);
  return relative !== '' && relative !== '..' && !relative.startsWith('..' + path.sep) && !path.isAbsolute(relative);
}

function projectFile(root, filename) {
  if (typeof filename !== 'string') throw new Error('任务内文件名无效');
  const picked = fs.realpathSync(path.resolve(root, filename));
  if (!inside(fs.realpathSync(root), picked) || !fs.statSync(picked).isFile()) {
    throw new Error('文件不在当前任务内');
  }
  return picked;
}

function bytes(range, size) {
  if (range == null) return {start:0, end:size - 1, status:200};
  const parsed = /^bytes=(\d*)-(\d*)$/.exec(range);
  if (!parsed || (!parsed[1] && !parsed[2])) return null;
  const start = parsed[1] ? Number(parsed[1]) : Math.max(0, size - Number(parsed[2]));
  const end = parsed[1] && parsed[2] ? Math.min(Number(parsed[2]), size - 1) : size - 1;
  if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start > end || start >= size) return null;
  return {start, end, status:206};
}

class Media {
  constructor() {
    this.files = new Map();
  }
  url(filename) {
    if (!mime.has(path.extname(filename).toLowerCase())) return null;
    const existing = [...this.files].find(([, file]) => file === filename);
    const token = existing?.[0] ?? randomUUID();
    this.files.set(token, filename);
    return 'hanis://media/' + token;
  }
  response(request) {
    const uri = new URL(request.url);
    const filename = uri.host === 'media' && this.files.get(uri.pathname.slice(1));
    if (!filename || !['GET','HEAD'].includes(request.method)) return new Response(null, {status:404});
    let size;
    try { size = fs.statSync(filename).size; } catch { return new Response(null, {status:404}); }
    const range = bytes(request.headers.get('range'), size);
    if (!range) return new Response(null, {status:416, headers:{'Content-Range': `bytes */${size}`}});
    const headers = {'Content-Type':mime.get(path.extname(filename).toLowerCase()), 'Accept-Ranges':'bytes',
      'Content-Length':String(range.end - range.start + 1)};
    if (range.status === 206) headers['Content-Range'] = `bytes ${range.start}-${range.end}/${size}`;
    if (request.method === 'GET' && headers['Content-Type'].startsWith('image/')) {
      const pixels = fs.readFileSync(filename).subarray(range.start,range.end+1);
      return new Response(pixels,{status:range.status,headers});
    }
    const body = request.method === 'HEAD' || size === 0 ? null :
      Readable.toWeb(fs.createReadStream(filename, {start:range.start, end:range.end}));
    return new Response(body, {status:range.status, headers});
  }
}

module.exports = { Media, bytes, inside, projectFile };

/*
[INPUT] 本机融合预览数据、共享色表、同步视口与强度控制。
[OUTPUT] 当前强度下的视口预览与原尺寸下载链接。
[POS] 仅在已完成的融合对照页运行。
[PROTOCOL]: Update this header on change, then check AGENTS.md
*/
function createFusionPreview(id, panel, cividis) {
  const controls = document.getElementById("fusion-controls");
  const slider = document.getElementById("fusion-strength");
  const readout = document.getElementById("fusion-value");
  const reset = document.getElementById("fusion-reset");
  const status = document.getElementById("fusion-status");
  const canvas = document.createElement("canvas");
  canvas.className = "fusion-surface";
  canvas.setAttribute("aria-label", "可调融合深度预览");
  canvas.setAttribute("role", "img");
  canvas.hidden = true;
  panel.append(canvas);
  const context = canvas.getContext("2d", { alpha: false });
  const links = Array.from(document.querySelectorAll("#downloads a"))
    .filter(link => /\/merged(?:16)?\.(png|npz)$/.test(new URL(link.href).pathname))
    .map(link => [link, link.href]);
  let data;
  let frame = 0;
  let view;

  async function load() {
    if (!context || typeof DecompressionStream !== "function") throw new Error();
    const paletteQuery = cividis ? "?palette=cividis" : "";
    const response = await fetch("/api/jobs/" + id + "/fusion-data" + paletteQuery);
    if (!response.ok || !response.body) throw new Error();
    const unpacked = response.body.pipeThrough(new DecompressionStream("gzip"));
    const buffer = await new Response(unpacked).arrayBuffer();
    const header = new DataView(buffer);
    const width = header.getUint32(0, true);
    const height = header.getUint32(4, true);
    const count = width * height;
    const headerSize = 16;
    const colorsLength = 256 * 3;
    if (buffer.byteLength !== headerSize + colorsLength + count * 4) throw new Error();
    const palette = new Uint8Array(buffer, headerSize, colorsLength);
    const base = new Int16Array(buffer, headerSize + colorsLength, count);
    const detail = new Int16Array(buffer, headerSize + colorsLength + count * 2, count);
    return { width, height, palette, base, detail,
      baseUnit: header.getFloat32(8, true), detailUnit: header.getFloat32(12, true) };
  }

  function draw() {
    frame = 0;
    const strength = Number(slider.value);
    canvas.hidden = !data || !view || strength === 100;
    if (canvas.hidden) return;
    const { width, height, palette, base, detail, baseUnit, detailUnit } = data;
    const pixelRatio = Math.min(2, window.devicePixelRatio || 1);
    const columns = Math.max(1, Math.round(panel.clientWidth * pixelRatio));
    const rows = Math.max(1, Math.round(panel.clientHeight * pixelRatio));
    if (canvas.width !== columns) canvas.width = columns;
    if (canvas.height !== rows) canvas.height = rows;
    const image = context.createImageData(columns, rows);
    const { x, y, imageWidth, imageHeight } = view;
    const gain = detailUnit * strength / 100;
    const offsetX = (panel.clientWidth - imageWidth) / 2 + x;
    const offsetY = (panel.clientHeight - imageHeight) / 2 + y;
    const columnSamples = new Int32Array(columns);
    for (let j = 0; j < columns; j++) {
      columnSamples[j] = Math.floor(((j + .5) * panel.clientWidth / columns - offsetX) / imageWidth * width);
    }
    let output = 0;
    for (let i = 0; i < rows; i++) {
      const sy = Math.floor(((i + .5) * panel.clientHeight / rows - offsetY) / imageHeight * height);
      const rowOffset = sy * width;
      for (const sx of columnSamples) {
        if (sy < 0 || sy >= height || sx < 0 || sx >= width) {
          image.data.set([14, 20, 27], output);
        } else {
          const index = rowOffset + sx;
          const signal = base[index] * baseUnit + detail[index] * gain;
          const color = 3 * Math.min(255, Math.max(0, Math.floor(signal * 255 + (cividis ? .5 : 0))));
          image.data[output] = palette[color];
          image.data[output + 1] = palette[color + 1];
          image.data[output + 2] = palette[color + 2];
        }
        image.data[output + 3] = 255;
        output += 4;
      }
    }
    context.putImageData(image, 0, 0);
  }

  function schedule() {
    if (!frame) frame = requestAnimationFrame(draw);
  }

  function setStrength() {
    const strength = Number(slider.value);
    readout.value = strength + "%";
    for (const [link, originalURL] of links) {
      const target = new URL(originalURL);
      if (strength !== 100) target.searchParams.set("strength", strength);
      link.href = target.href;
    }
    reset.disabled = strength === 100;
    schedule();
  }
  controls.hidden = false;
  status.textContent = "正在准备实时预览…";
  slider.addEventListener("input", setStrength);
  reset.addEventListener("click", () => {
    slider.value = "100";
    setStrength();
  });
  load().then(result => {
    data = result;
    slider.disabled = false;
    status.textContent = "";
    setStrength();
  }).catch(() => { status.textContent = "实时预览载入失败，当前可查看并下载 100% 版本。"; });
  return geometry => {
    view = geometry;
    schedule();
  };
}

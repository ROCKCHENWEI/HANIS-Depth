/*
[INPUT]: 浏览器文件、页面节点和同源任务接口。
[OUTPUT]: 推理状态、同步视频、共同色标、区域统计、联动对照和原尺寸下载。
[POS]: 浏览器交互层。服务器负责推理和输出。
[PROTOCOL]: Update this header on change, then check AGENTS.md
*/
const byId = (id) => document.getElementById(id);
const drop = byId("drop");
const input = byId("file");
const choose = byId("choose");
const model = byId("model");
const compare = byId("compare");
const workspace = byId("workspace");
const second = byId("second");
const merged = byId("merged");
const secondPane = byId("second-pane");
const mergedPane = byId("merged-pane");
const modelTitle = { v2: "Depth Anything V2 Large", hplus: "Depth Pro 2 H+" };
const sample = byId("sample");
const sequence = byId("sequence");
const sync = byId("sync");
const original = byId("original");
const depth = byId("depth");
const results = byId("results");
const reviewLink = byId("review-link");
const downloads = byId("downloads");
const videoExtensions = /\.(mov|mp4|m4v|avi|mkv|webm|mpg|mpeg|mts)$/i;
const maxUpload = 1024 ** 3;
let busy = false;
let objectUrl;
let selectedFile;
const videoFile = (file) => videoExtensions.test(file.name) || file.type.startsWith("video/");

function status(message, state = "idle") {
  byId("status").dataset.state = state;
  byId("message").textContent = message;
}

function lock(working) {
  busy = working;
  for (const control of [input, choose, sample, sequence, model]) control.disabled = working;
  compare.disabled = working || !selectedFile || videoFile(selectedFile);
}

function placeholder(slot, message) {
  const box = document.createElement("div");
  box.className = "empty";
  box.textContent = message;
  slot.replaceChildren(box);
}

function media(slot, isVideo, url, label, timeout = 10000) {
  const element = document.createElement(isVideo ? "video" : "img");
  const loaded = new Promise((resolve) => {
    const timer = setTimeout(() => resolve(false), timeout);
    const settle = (success) => {
      clearTimeout(timer);
      resolve(success);
    };
    element.addEventListener(isVideo ? "loadeddata" : "load", () => settle(true), { once: true });
    element.addEventListener("error", () => settle(false), { once: true });
  });
  if (isVideo) {
    element.controls = true;
    element.playsInline = true;
    element.preload = "auto";
    element.setAttribute("aria-label", label);
    if (slot === depth) element.muted = true;
  } else {
    element.alt = label;
  }
  element.src = url;
  slot.replaceChildren(element);
  return loaded;
}

function upload(file, fallback, saveSequence, mode) {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("POST", "/api/jobs");
    request.responseType = "json";
    request.setRequestHeader("Content-Type", "application/octet-stream");
    request.setRequestHeader("X-Filename", encodeURIComponent(file.name));
    request.setRequestHeader("X-Source-Preview", fallback ? "1" : "0");
    request.setRequestHeader("X-Sequence", saveSequence ? "1" : "0");
    request.setRequestHeader("X-Model", mode);
    request.upload.onprogress = (event) => {
      if (event.lengthComputable) {
        status(`正在传入本机模型 · ${Math.round(100 * event.loaded / event.total)}%`, "working");
      }
    };
    request.onerror = () => reject(new Error("无法连接本机服务。"));
    request.onload = () => {
      const data = request.response;
      if (request.status === 202 && data?.statusUrl) resolve(data.statusUrl);
      else reject(new Error(data?.error || "上传失败，请重试。"));
    };
    request.send(file);
  });
}

async function waitForResult(url) {
  for (;;) {
    const response = await fetch(url, { cache: "no-store" });
    if (!response.ok) throw new Error("无法读取任务状态，请检查本机服务。");
    const job = await response.json();
    if (job.status === "done") return job;
    if (job.status === "error") throw new Error(job.error);
    if (job.stage && byId("message").textContent !== job.stage) status(job.stage, "working");
    await new Promise((resolve) => setTimeout(resolve, 700));
  }
}

function mountDownloads(list, grouped) {
  const groups = new Map();
  downloads.replaceChildren();
  for (const { label, url, group } of list) {
    let target = downloads;
    if (grouped) {
      if (!groups.has(group)) {
        const section = document.createElement("div");
        section.className = "download-group";
        const heading = document.createElement("span");
        heading.className = "download-label";
        heading.textContent = group;
        section.append(heading);
        downloads.append(section);
        groups.set(group, section);
      }
      target = groups.get(group);
    }
    const link = document.createElement("a");
    link.className = "download";
    link.href = url;
    link.download = "";
    link.textContent = label;
    link.setAttribute("aria-label", grouped ? group + " " + label : label);
    target.append(link);
  }
  results.hidden = false;
}

async function run(file = selectedFile) {
  if (busy || !file) return;
  if (!file.size || file.size > maxUpload) {
    status("请选择大于 0 字节且不超过 1 GB 的文件。", "error");
    return;
  }
  selectedFile = file;
  const isVideo = videoFile(file);
  const mode = isVideo ? "hplus" : model.value;
  const dual = mode === "compare";
  const saveSequence = sequence.checked && isVideo;
  lock(true);
  results.hidden = true;
  reviewLink.hidden = true;
  sync.hidden = true;
  sync.disabled = true;
  sync.textContent = "同步播放";
  workspace.classList.toggle("is-compare", dual);
  secondPane.hidden = !dual;
  mergedPane.hidden = !dual;
  byId("merged-size").textContent = "";
  byId("depth-title").textContent = modelTitle[dual ? "v2" : mode];
  byId("filename").textContent = file.name;
  byId("filename").title = file.name;
  for (const video of document.querySelectorAll(".media-slot video")) video.pause();
  if (objectUrl) URL.revokeObjectURL(objectUrl);
  objectUrl = URL.createObjectURL(file);
  status("正在读取文件…", "working");
  placeholder(depth, "正在等待深度结果");
  if (dual) {
    placeholder(second, "正在等待 H+");
    placeholder(merged, "正在等待两份深度结果");
  }

  try {
    const native = await media(original, isVideo, objectUrl, "原始画面", 1800);
    if (!native) placeholder(original, "正在准备浏览器可播放的原件预览");
    const url = await upload(file, !native, saveSequence, mode);
    status(isVideo ? "H+ 正在处理视频，耗时取决于分辨率和时长…" : "正在启动本机模型…", "working");
    const job = await waitForResult(url);
    const originalLoaded = job.original ? media(original, isVideo, job.original, "原始画面") : native;
    const previewTargets = dual
      ? [[depth, job.previews.v2, modelTitle.v2], [second, job.previews.hplus, modelTitle.hplus],
         [merged, job.previews.merged, "融合深度"]]
      : [[depth, job.preview, modelTitle[mode]]];
    const depthLoaded = Promise.all(previewTargets.map(async ([slot, source, label]) => {
      if (!source) {
        placeholder(slot, "此项未生成");
        return false;
      }
      const loaded = await media(slot, isVideo, source, label + " 深度预览");
      if (!loaded) placeholder(slot, "可下载结果后查看");
      return loaded;
    }));
    mountDownloads(job.downloads, dual);
    if (dual && job.size && job.previews.merged) {
      byId("merged-size").textContent = job.size.join(" × ");
      reviewLink.href = "?job=" + new URL(url, location.href).pathname.split("/").pop();
      reviewLink.hidden = false;
    }
    const [hasOriginal, loaded] = await Promise.all([originalLoaded, depthLoaded]);
    if (!hasOriginal) placeholder(original, "浏览器无法预览这个文件");
    sync.hidden = !isVideo || !hasOriginal || !loaded[0];
    sync.disabled = sync.hidden;
    const notes = [];
    if (job.failed?.length) notes.push(job.failed.join("、") + "未完成");
    if (job.v2InputSize && job.size && job.v2InputSize.join() !== job.size.join()) {
      notes.push("V2 推理 " + job.v2InputSize.join(" × ") + " · 导出 " + job.size.join(" × "));
    }
    if (!hasOriginal || (!loaded.every(Boolean) && !job.failed?.length)) notes.push("部分预览不可用");
    status(["深度结果已生成", ...notes].join(" · "), "done");
  } catch (error) {
    placeholder(depth, "暂无深度结果");
    if (dual) {
      placeholder(second, "暂无 H+ 结果");
      placeholder(merged, "暂无融合结果");
    }
    if (!original.querySelector("img,video")) placeholder(original, "无法预览这个文件");
    status(error.message === "Failed to fetch" ? "无法连接本机服务。" : error.message, "error");
  } finally {
    lock(false);
  }
}

model.addEventListener("change", () => {
  if (selectedFile && !videoFile(selectedFile)) void run();
  else if (!selectedFile) byId("depth-title").textContent = modelTitle[model.value] || modelTitle.v2;
});
compare.addEventListener("click", () => {
  model.value = "compare";
  void run();
});
choose.addEventListener("click", () => input.click());
input.addEventListener("change", () => {
  const file = input.files[0];
  input.value = "";
  if (file) void run(file);
});
sample.addEventListener("click", async () => {
  if (busy) return;
  lock(true);
  try {
    const response = await fetch("/sample.jpg");
    if (!response.ok) throw new Error("无法读取样图。");
    const photo = await response.blob();
    lock(false);
    void run(new File([photo], "Depth-Pro-2-样图.jpg", { type: "image/jpeg" }));
  } catch {
    lock(false);
    status("无法读取样图。", "error");
  }
});

for (const eventName of ["dragover", "drop"]) {
  window.addEventListener(eventName, (event) => {
    if (event.dataTransfer.types.includes("Files")) event.preventDefault();
  });
}
drop.addEventListener("dragover", (event) => {
  if (busy || !event.dataTransfer.types.includes("Files")) return;
  event.dataTransfer.dropEffect = "copy";
  drop.classList.add("is-dragging");
});
drop.addEventListener("dragleave", (event) => {
  if (!drop.contains(event.relatedTarget)) drop.classList.remove("is-dragging");
});
drop.addEventListener("drop", (event) => {
  drop.classList.remove("is-dragging");
  if (busy) return;
  const files = event.dataTransfer.files;
  if (files.length === 1) void run(files[0]);
  else if (files.length > 1) status("每次处理一个文件，请重新拖入。", "error");
});

sync.addEventListener("click", async () => {
  const source = original.querySelector("video");
  const effect = depth.querySelector("video");
  if (!source || !effect) return;
  if (!source.paused && !effect.paused) {
    source.pause();
    effect.pause();
    sync.textContent = "同步播放";
    return;
  }
  if (source.ended) source.currentTime = 0;
  effect.currentTime = Math.min(source.currentTime, effect.duration || source.currentTime);
  try {
    await Promise.all([source.play(), effect.play()]);
    sync.textContent = "暂停播放";
  } catch {
    source.pause();
    effect.pause();
    sync.textContent = "同步播放";
    status("无法同步播放，请使用视频控件。", "error");
  }
});
for (const slot of [original, depth]) {
  slot.addEventListener("pause", () => {
    sync.textContent = "同步播放";
  }, true);
}

async function readReviewScale(id) {
  const base = "/api/jobs/" + id + "/";
  try {
    const response = await fetch(base + "relative-scale.json", { cache: "no-store" });
    return response.ok ? { ...await response.json(), base } : null;
  } catch {
    return null;
  }
}

function mountReviewScale(scale) {
  const fit = scale.alignment;
  const label = {
    passed: "H+ 全局对齐通过",
    diagnostic: "H+ 全局对齐未通过 · 候选仅供诊断",
    unavailable: "H+ 全局对齐不可用 · 使用独立色标",
  }[fit.state];
  const metrics = fit.p50 == null ? "" : ` · 留出 ${fit.validation} 格 · 分差 P50 ${fit.p50.toFixed(1)}`
    + ` / P90 ${fit.p90.toFixed(1)} 分 · ρ ${fit.rho?.toFixed(2) ?? "—"}`;
  const alignment = byId("hplus-alignment");
  alignment.dataset.state = fit.state;
  alignment.textContent = label + metrics;
  byId("review-region-alignment").textContent = label + metrics;
  const [lo, hi] = scale.anchors.map(value => Number(value.toPrecision(6)));
  byId("scale-anchors").textContent = `${scale.palette} · V2 P02 ${lo} / P98 ${hi}`;
  byId("cividis-ramp").src = scale.base + "relative-legend.png";
  byId("relative-scale").hidden = false;
  byId("review-colors").hidden = true;
  byId("v2-review-role").hidden = false;
  const hplus = byId("hplus-review-role");
  hplus.textContent = { passed: "前景轮廓", diagnostic: "对齐候选", unavailable: "独立色标" }[fit.state];
  hplus.title = "前景轮廓 · 米制深度见 H+ NPZ";
  hplus.hidden = false;
  byId("strength-scale-note").textContent = "Cividis · 共用 0–100 标尺";
}

function showRegionStats(preset) {
  const section = byId("review-region");
  section.hidden = !preset.values;
  if (section.hidden) return;
  byId("review-region-title").textContent = preset.label + " · 区域分位数";
  byId("review-region-role").textContent = preset.role + " · 截断前分值";
  byId("review-region-box").textContent = "取样框 " + preset.box.join(" / ") + " px";
  const models = [["v2", "V2"], ["hplus", "H+ 对齐"], ["100", "融合 100%"], ["140", "融合 140%"]];
  const rows = models.map(([key, name]) => {
    const row = document.createElement("tr");
    const heading = document.createElement("th");
    heading.scope = "row";
    heading.textContent = name;
    row.append(heading);
    const stats = preset.values[key];
    const values = stats?.quantiles?.map(value => value.toFixed(2)) ?? ["—", "—", "—"];
    for (const value of [...values, stats ? Number(stats.valid.toFixed(1)) + "%" : "—"]) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.append(cell);
    }
    return row;
  });
  byId("review-region-values").replaceChildren(...rows);
}

function enableReview(initialPanels, scene, renderFusion, scale) {
  const slider = byId("review-zoom");
  const label = byId("review-scale-value");
  const overview = byId("overview");
  const overviewPreset = { label: "全图", view: [1, .5, .5] };
  const fallbackLocations = [
    ["海面", 4.25, .82, .42], ["窗框", 3, .595, .405],
    ["杯口", 10, .685, .843], ["桌沿", 8, .716, .968], ["椅背", 8, .773, .792],
    ["室内桌椅", 2.5, .63, .78],
  ];
  const presets = scale?.regions ?? (scene === "sdqh0149"
    ? fallbackLocations.map(([label, ...view]) => ({ label, view })) : []);
  const presetButtons = new Map([[overview, overviewPreset]]);
  const panels = [];
  const view = { zoom: 1, x: .5, y: .5 };
  const outline = document.createElement("div");
  outline.className = "region-outline";
  outline.hidden = true;
  outline.setAttribute("aria-hidden", "true");
  if (initialPanels.includes(original)) original.append(outline);
  let activePreset = overviewPreset;
  let selectedBox;
  let drag;
  const clamp = (n, min, max) => Math.min(max, Math.max(min, n));

  function limits(panel) {
    const image = panel.querySelector("img");
    const fit = Math.min(panel.clientWidth / image.naturalWidth, panel.clientHeight / image.naturalHeight);
    const width = image.naturalWidth * fit * view.zoom;
    const height = image.naturalHeight * fit * view.zoom;
    return { image, width, height,
      minX: Math.min(.5, panel.clientWidth / width / 2),
      minY: Math.min(.5, panel.clientHeight / height / 2) };
  }

  function render() {
    slider.value = view.zoom;
    label.value = view.zoom.toFixed(2).replace(/\.?0+$/, "") + "×";
    for (const [button, preset] of presetButtons) {
      button.setAttribute("aria-pressed", String(preset === activePreset));
    }
    for (const panel of panels) {
      const { image, width, height, minX, minY } = limits(panel);
      const x = (.5 - clamp(view.x, minX, 1 - minX)) * width;
      const y = (.5 - clamp(view.y, minY, 1 - minY)) * height;
      image.style.transform = `translate(${x}px, ${y}px) scale(${view.zoom})`;
      if (panel === merged) renderFusion?.({ x, y, imageWidth: width, imageHeight: height });
      if (panel === original && selectedBox) {
        const [left, top, right, bottom] = selectedBox;
        const px = width / image.naturalWidth;
        const py = height / image.naturalHeight;
        outline.style.left = `${(panel.clientWidth - width) / 2 + x + left * px}px`;
        outline.style.top = `${(panel.clientHeight - height) / 2 + y + top * py}px`;
        outline.style.width = `${(right - left) * px}px`;
        outline.style.height = `${(bottom - top) * py}px`;
      }
    }
  }

  function selectPreset(preset) {
    const [zoom, x, y] = preset.view;
    activePreset = preset;
    selectedBox = preset.box;
    outline.hidden = !selectedBox;
    Object.assign(view, { zoom, x, y });
    showRegionStats(preset);
    render();
  }
  function mountPresets(container, locations, scrollTarget) {
    for (const preset of locations) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "secondary";
      button.textContent = preset.label;
      button.addEventListener("click", () => {
        selectPreset(preset);
        if (scrollTarget && !scrollTarget.hidden) scrollTarget.scrollIntoView({ block: "nearest" });
      });
      presetButtons.set(button, preset);
      container.append(button);
    }
    container.hidden = false;
  }
  overview.addEventListener("click", () => selectPreset(overviewPreset));
  mountPresets(byId("review-presets"), presets, byId("review-region"));
  slider.addEventListener("input", () => {
    view.zoom = Number(slider.value);
    activePreset = undefined;
    render();
  });

  const resize = new ResizeObserver(render);
  function attachPanel(panel) {
    panels.push(panel);
    panel.querySelector("img").draggable = false;
    panel.addEventListener("pointerdown", (event) => {
      if (event.button !== 0 || view.zoom <= 1 || drag) return;
      drag = { id: event.pointerId, x: event.clientX, y: event.clientY };
      panel.setPointerCapture(event.pointerId);
    });
    panel.addEventListener("pointermove", (event) => {
      if (event.pointerId !== drag?.id) return;
      const { width, height, minX, minY } = limits(panel);
      view.x = clamp(view.x - (event.clientX - drag.x) / width, minX, 1 - minX);
      view.y = clamp(view.y - (event.clientY - drag.y) / height, minY, 1 - minY);
      drag.x = event.clientX;
      drag.y = event.clientY;
      activePreset = undefined;
      render();
    });
    for (const name of ["pointerup", "pointercancel", "lostpointercapture"]) {
      panel.addEventListener(name, (event) => {
        if (event.pointerId === drag?.id) drag = undefined;
      });
    }
    resize.observe(panel);
  }
  initialPanels.forEach(attachPanel);
  render();
  return slots => {
    if (presets.length && slots.length === 2) {
      mountPresets(byId("strength-presets"), [overviewPreset, ...presets], byId("strength-comparison"));
    }
    slots.forEach(attachPanel);
    render();
  };
}

async function mountStrengthComparison(job, scale) {
  const file = job.downloads.find(({ url }) => new URL(url, location.href).pathname.endsWith("/merged16.png"));
  if (!file) return [];

  const source = new URL(file.url, location.href);
  byId("fusion-default-export").href = source.href;
  source.searchParams.delete("download");
  const strengthened = new URL(source);
  strengthened.searchParams.set("strength", "140");
  byId("strength-comparison").hidden = false;

  const reference = merged.querySelector("img");
  const views = scale
    ? [100, 140].map(strength => [strength, scale.base + `relative-fusion-${strength}.png`])
    : [[100, source.href], [140, strengthened.href]];
  const slots = await Promise.all(views.map(async ([strength, url]) => {
    const slot = byId("strength-" + strength);
    const loaded = await media(slot, false, url, strength + "% 融合逆深度");
    const image = slot.querySelector("img");
    if (loaded && image.naturalWidth === reference.naturalWidth && image.naturalHeight === reference.naturalHeight) {
      return slot;
    }
    placeholder(slot, strength + "% 预览暂时无法打开");
    return null;
  }));
  return slots.filter(Boolean);
}

async function openReview(id, scene) {
  document.body.classList.add("review-page");
  for (const node of [drop, model.closest(".model-controls"), document.querySelector(".options"),
    original.closest(".pane")]) node.hidden = true;
  workspace.classList.add("is-review");
  byId("title").textContent = "三图联动对照";
  byId("subtitle").textContent = "缩放或拖动任意一张深度图，另外两张会同步。";
  byId("review-tools").hidden = false;
  byId("review-colors").hidden = false;
  const slider = byId("review-zoom");
  slider.disabled = true;
  byId("overview").disabled = true;
  secondPane.hidden = false;
  mergedPane.hidden = false;
  const views = [[depth, "v2", modelTitle.v2], [second, "hplus", modelTitle.hplus], [merged, "merged", "融合"]];
  for (const [slot] of views) placeholder(slot, "正在载入已有结果");
  status("正在打开已有任务…", "working");
  try {
    if (!/^[a-f0-9]{32}$/.test(id)) throw new Error("任务链接无效。");
    const response = await fetch("/api/jobs/" + id, { cache: "no-store" });
    if (!response.ok) throw new Error("本机服务找不到这次任务。");
    const job = await response.json();
    if (job.status !== "done" || !views.every(([, key]) => job.previews?.[key])) {
      throw new Error("这个任务暂无完整的三份深度结果。");
    }
    const panels = views.map(([slot]) => slot);
    let referenceLoaded = false;
    if (job.reviewOriginal) {
      original.closest(".pane").hidden = false;
      workspace.classList.add("is-review-with-source");
      byId("original-title").textContent = "原图";
      placeholder(original, "正在载入原图");
    }
    const referenceLoad = job.reviewOriginal ? media(original, false, job.reviewOriginal, "原图") : false;
    let scale = await readReviewScale(id);
    const loadViews = sources => Promise.all(views.map(([slot, key, name]) =>
      media(slot, false, sources[key], name + " 深度预览")));
    const sources = scale ? {
      v2: scale.base + "relative-v2.png",
      hplus: scale.alignment.state === "unavailable" ? job.previews.hplus : scale.base + "relative-hplus.png",
      merged: scale.base + "relative-fusion-100.png",
    } : job.previews;
    let loaded = await loadViews(sources);
    if (scale && !loaded.every(Boolean)) {
      scale = null;
      loaded = await loadViews(job.previews);
    }
    const loadedReference = await referenceLoad;
    if (!loaded.every(Boolean)) throw new Error("一张或多张深度图暂时无法打开。");
    if (job.reviewOriginal) {
      const reference = original.querySelector("img");
      const depthImage = depth.querySelector("img");
      referenceLoaded = loadedReference
        && reference.naturalWidth === depthImage.naturalWidth
        && reference.naturalHeight === depthImage.naturalHeight;
      if (referenceLoaded) {
        panels.unshift(original);
        byId("title").textContent = "四图联动对照";
      } else {
        placeholder(original, "原图像素尺寸不匹配或暂时无法打开");
      }
    }
    if (job.size) byId("merged-size").textContent = job.size.join(" × ");
    if (scale) mountReviewScale(scale);
    mountDownloads(job.downloads, true);
    slider.disabled = false;
    byId("overview").disabled = false;
    const renderFusion = job.downloads.some(item => item.url.includes("/merged.npz?"))
      ? createFusionPreview(id, merged, Boolean(scale)) : undefined;
    const attachComparison = enableReview(panels, scene, renderFusion, scale);
    void mountStrengthComparison(job, scale).then(attachComparison);
    const prefix = (scale ? scale.regions.length : scene === "sdqh0149") ? "SDQH0149 · " : "";
    byId("subtitle").textContent = prefix + "所有预览同步缩放和拖动";
    const message = referenceLoaded ? "已打开原图与原尺寸结果" : "已打开原尺寸深度结果";
    status(message + (scale ? "" : " · 共同标尺暂不可用"), "done");
  } catch (error) {
    status(error.message, "error");
  }
}

const reviewQuery = new URLSearchParams(location.search);
if (reviewQuery.has("job")) void openReview(reviewQuery.get("job"), reviewQuery.get("scene"));

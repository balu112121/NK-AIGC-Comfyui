// NK-AIGC-Comfyui/web/js/persistent_image_display.js
// 南光AIGC-持久显示图像（子节点）前端
//
// 后端 NK_AIGC_PersistentImage 把图落盘后，会带回 ui.images 与 ui.nk_persist。
// 这个文件负责三件事：
//   1. 把 ui.images 渲染成节点上的预览（优先 DOM 控件，老前端退回画布绘制）；
//   2. 把文件名、尺寸、批次列表写进 node.properties，跟着工作流一起存；
//   3. 打开工作流 / 重启 ComfyUI 后按存档重新读图，节点上一直有图。
//
// 改完只需 Ctrl+F5 刷新浏览器，不用重启 ComfyUI。

import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE_ID = "NK_AIGC_PersistentImage";
const PROP_KEY = "nk_persist_image";
const MIN_H = 96;
const DEFAULT_H = 360;

const stateOf = (node) => (node.properties && node.properties[PROP_KEY]) || null;

function setState(node, state) {
  node.properties = node.properties || {};
  if (state) node.properties[PROP_KEY] = state;
  else delete node.properties[PROP_KEY];
}

function widgetOf(node, name) {
  return node.widgets ? node.widgets.find((w) => w.name === name) : null;
}

function maxPreviewHeight(node) {
  const value = Number(widgetOf(node, "预览高度")?.value);
  if (!Number.isFinite(value) || value <= 0) return DEFAULT_H;
  return Math.max(MIN_H, Math.round(value));
}

function viewUrl(state, bust) {
  const query = new URLSearchParams({
    filename: state.filename,
    subfolder: state.subfolder || "",
    type: state.type || "output",
  });
  if (bust) query.set("nk_v", String(Date.now()));
  const path = `/view?${query.toString()}`;
  try {
    return typeof api.apiURL === "function" ? api.apiURL(path) : path;
  } catch (_) {
    return path;
  }
}

// 归档副本走插件自己的路由（user/nk_aigc_persist），output 被清也读得到
function persistUrl(name, bust) {
  const query = new URLSearchParams({ name });
  if (bust) query.set("nk_v", String(Date.now()));
  const path = `/nk_aigc/persist_image?${query.toString()}`;
  try {
    return typeof api.apiURL === "function" ? api.apiURL(path) : path;
  } catch (_) {
    return path;
  }
}

// 图片被同名覆盖后浏览器会吃缓存，这里统一加个时间戳绕开
function redraw(node) {
  try {
    if (app?.canvas?.setDirty) app.canvas.setDirty(true, true);
    else if (app?.graph?.setDirtyCanvas) app.graph.setDirtyCanvas(true, true);
  } catch (_) { /* noop */ }
}

function caption(state) {
  const bits = [state.filename];
  if (state.width && state.height) bits.push(`${state.width}×${state.height}`);
  if (state.count > 1) bits.push(`第 ${state.index}/${state.count} 帧`);
  return bits.join("  ·  ");
}

function hookWidget(node, name, after) {
  const w = widgetOf(node, name);
  if (!w) return;
  const origin = w.callback;
  w.callback = function (...args) {
    const out = origin?.apply(this, args);
    try {
      after();
    } catch (err) {
      console.warn("[南光AIGC-持久显示图像]", err);
    }
    return out;
  };
}

/* ────────────────────────────── 预览体 ────────────────────────────── */

function buildDomPreview(node) {
  const box = document.createElement("div");
  box.style.cssText = [
    "position:relative",
    "width:100%",
    "height:100%",
    "max-height:100%",
    "box-sizing:border-box",
    "display:flex",
    "align-items:center",
    "justify-content:center",
    "border-radius:6px",
    "overflow:hidden",
    "background:rgba(127,127,127,0.10)",
  ].join(";");

  const img = document.createElement("img");
  img.alt = "持久显示图像";
  img.draggable = false;
  img.decoding = "async";
  img.style.cssText = "max-width:100%;max-height:100%;object-fit:contain;display:none;";

  const hint = document.createElement("div");
  hint.textContent = "未接收图像";
  hint.style.cssText =
    "font-size:12px;line-height:1.7;text-align:center;padding:8px;opacity:0.62;user-select:none;white-space:pre-line;";

  const bar = document.createElement("div");
  bar.style.cssText = [
    "position:absolute",
    "left:0",
    "right:0",
    "bottom:0",
    "padding:4px 8px",
    "font-size:11px",
    "line-height:1.5",
    "color:#fff",
    "background:linear-gradient(to top, rgba(0,0,0,0.55), rgba(0,0,0,0))",
    "white-space:nowrap",
    "overflow:hidden",
    "text-overflow:ellipsis",
    "pointer-events:none",
    "display:none",
  ].join(";");

  box.append(img, hint, bar);

  const domWidget = node.addDOMWidget("持久图像预览", "nk_preview", box, {
    serialize: false,
    hideOnZoom: false,
    getValue: () => null,
    setValue: () => {},
    // 新版前端按这两个回调算控件高度，闭包读实时值，改「预览高度」立刻生效
    getMinHeight: () => node._nkPreviewH || DEFAULT_H,
    getMaxHeight: () => node._nkPreviewH || DEFAULT_H,
  });

  // 极老的版本有这个方法但不返回控件，退回画布绘制
  if (!domWidget) {
    box.remove();
    return null;
  }

  node._nkPreviewH = DEFAULT_H;
  domWidget.computeSize = (width) => [width, node._nkPreviewH || DEFAULT_H];
  domWidget.serialize = false;

  node._nkPreview = { useDom: true, box, img, hint, bar, widget: domWidget };
  return node._nkPreview;
}

function buildCanvasPreview(node) {
  const img = new Image();
  const preview = { useDom: false, img, widget: null };
  node._nkPreview = preview;
  node._nkPreviewH = DEFAULT_H;

  const origin = node.onDrawForeground;
  node.onDrawForeground = function (ctx) {
    origin?.apply(this, arguments);
    drawOnCanvas(this, ctx);
  };
  return preview;
}

function drawOnCanvas(node, ctx) {
  const preview = node._nkPreview;
  if (!preview || preview.useDom) return;
  const { img } = preview;
  if (!img || !img.complete || !img.naturalWidth) return;
  if (node.flags && node.flags.collapsed) return;

  const widgets = node.widgets || [];
  let top = 42;
  if (widgets.length) {
    const last = widgets[widgets.length - 1];
    if (typeof last.last_y === "number") top = last.last_y + 30;
  }

  const pad = 10;
  const width = Math.max(40, node.size[0] - pad * 2);
  const height = node._nkPreviewH || DEFAULT_H;
  const y = Math.min(top, Math.max(0, node.size[1] - height - pad));

  const scale = Math.min(width / img.naturalWidth, height / img.naturalHeight);
  const w = img.naturalWidth * scale;
  const h = img.naturalHeight * scale;

  try {
    ctx.drawImage(img, pad + (width - w) / 2, y + (height - h) / 2, w, h);
  } catch (_) { /* noop */ }
}

/* ────────────────────────────── 布局 ────────────────────────────── */

function applyHeight(node) {
  if (node._nkBusy) return;
  const state = stateOf(node);
  const limit = maxPreviewHeight(node);
  const width = Math.max(160, (node.size?.[0] || 360) - 20);

  const imgW = Number(state?.width) || node._nkPreview?.img?.naturalWidth || 0;
  const imgH = Number(state?.height) || node._nkPreview?.img?.naturalHeight || 0;

  let height = limit;
  if (imgW > 0 && imgH > 0) height = Math.min(limit, Math.round((width * imgH) / imgW));
  height = Math.max(MIN_H, height);
  node._nkPreviewH = height;

  const preview = node._nkPreview;
  if (preview?.useDom) {
    if (preview.widget) preview.widget.computeSize = (w) => [w, height];
    // style 里同时有 max-height:100%，槽位比这个高度矮时会被夹住，
    // 不会像之前那样压到下面的按钮上；槽位没给高度时仍按 px 显示
    if (preview.box) preview.box.style.height = `${height}px`;
  }

  node._nkBusy = true;
  try {
    const total = node.computeSize ? node.computeSize() : null;
    if (total && Number.isFinite(total[1])) {
      // 画布兜底时预览不占控件高度，得自己把这段加进去
      const extra = preview && !preview.useDom ? height + 12 : 0;
      node.setSize([node.size[0], total[1] + extra]);
    }
  } catch (_) { /* noop */ } finally {
    node._nkBusy = false;
  }
  redraw(node);
}

/* ────────────────────────────── 渲染 ────────────────────────────── */

function emptyHint(node, text) {
  const preview = node._nkPreview;
  if (!preview) return;
  if (preview.useDom) {
    preview.img.style.display = "none";
    preview.bar.style.display = "none";
    preview.hint.style.display = "";
    preview.hint.textContent = text;
  } else {
    preview.img.removeAttribute("src");
  }
  applyHeight(node);
}

function render(node, bust) {
  const preview = node._nkPreview;
  if (!preview) return;
  const state = stateOf(node);

  if (!state || !state.filename) {
    emptyHint(node, "未接收图像\n接上图像并运行后，图会一直留在这里");
    return;
  }

  const onLoad = () => {
    if (!state.width || !state.height) {
      state.width = preview.img.naturalWidth;
      state.height = preview.img.naturalHeight;
      setState(node, state);
    }
    if (preview.useDom) {
      preview.img.style.display = "block";
      preview.hint.style.display = "none";
      preview.bar.style.display = "";
      preview.bar.textContent = caption(state);
      preview.bar.title = state.path || "";
    }
    applyHeight(node);
  };

  const onError = () => {
    const text = state.type === "temp"
      ? "预览文件已随临时目录清理\n重跑一次本节点即可恢复"
      : "图像文件不存在或已被移动\n重跑一次本节点即可恢复显示";
    emptyHint(node, text);
  };

  const img = preview.img;
  img.onload = onLoad;
  // 优先读归档副本；读不到（老存档没有归档）再退回 /view 读 output 原文件
  let usedView = false;
  img.onerror = () => {
    if (!usedView && state.preview) {
      usedView = true;
      img.src = viewUrl(state, bust);
      return;
    }
    onError();
  };
  img.src = state.preview ? persistUrl(state.preview, bust) : viewUrl(state, bust);
}

/* ────────────────────────────── 交互 ────────────────────────────── */

function switchFrame(node) {
  const state = stateOf(node);
  if (!state || !Array.isArray(state.all) || !state.all.length) return;
  const index = Math.min(
    Math.max(1, Math.round(Number(widgetOf(node, "显示帧序号")?.value) || 1)),
    state.all.length,
  );
  const picked = state.all[index - 1];
  if (!picked) return;
  setState(node, { ...state, ...picked, index, count: state.all.length });
  render(node, true);
}

function addButtons(node) {
  const add = (label, handler, tooltip) => {
    const w = node.addWidget("button", label, null, handler);
    if (w) {
      w.serialize = false;
      w.options = Object.assign({}, w.options, { serialize: false });
      if (tooltip) w.tooltip = tooltip;
    }
    return w;
  };

  add("在浏览器打开", () => {
    const state = stateOf(node);
    if (!state) return;
    // 归档副本是原件，output 被清也能打开；没有归档时才回退到 /view
    const url = state.preview ? persistUrl(state.preview, true) : viewUrl(state, true);
    window.open(url, "_blank", "noopener,noreferrer");
  }, "按原尺寸在新标签页打开（读归档副本）");
  add("清除显示", () => {
    setState(node, null);
    render(node, false);
  }, "只清掉节点上的显示，不删磁盘文件");
}

// 后端把状态装在 nk_state 里，而且必须是「列表 + JSON 字符串」——
// 新版 ComfyUI 会把 ui 里的 dict 值压成键名列表，dict 传不过来。
function parseState(ui) {
  const raw = ui?.nk_state;
  const text = Array.isArray(raw) ? raw[0] : raw;
  if (typeof text === "string") {
    try {
      return JSON.parse(text);
    } catch (_) {
      return null;
    }
  }
  return text && typeof text === "object" ? text : null;
}

// 兼容旧后端：只有 images / nk_persist 的那种返回
function stateFromImages(ui) {
  const images = Array.isArray(ui?.images) ? ui.images : [];
  if (!images.length) return null;
  const meta = ui?.nk_persist && !Array.isArray(ui.nk_persist) ? ui.nk_persist : {};
  const frames = images.map((item) => ({
    filename: item.filename,
    subfolder: item.subfolder || "",
    type: item.type || "output",
    preview: item.nk_preview || "",
  }));
  const first = frames[0];
  return {
    ...first,
    width: Number(meta.width) || Number(images[0]?.metadata?.width) || 0,
    height: Number(meta.height) || Number(images[0]?.metadata?.height) || 0,
    count: frames.length,
    index: 1,
    path: meta.path || "",
    frames,
  };
}

function consume(node, message) {
  const payload = message || {};
  const ui = payload.ui && typeof payload.ui === "object" ? payload.ui : payload;

  const incoming = parseState(ui) || stateFromImages(ui);
  if (!incoming) return;

  const frames = (Array.isArray(incoming.frames) ? incoming.frames : [])
    .filter((item) => item && item.filename)
    .map((item) => ({
      filename: item.filename,
      subfolder: item.subfolder || "",
      type: item.type || "output",
      // 后端在 user/nk_aigc_persist 留的副本文件名，前端优先读它
      preview: item.preview || item.nk_preview || "",
    }));
  if (!frames.length) return;

  const want = Math.max(1, Math.round(Number(widgetOf(node, "显示帧序号")?.value) || 1));
  const index = Math.min(want, frames.length);
  const picked = frames[index - 1];

  // onExecuted 与全局 executed 事件可能都触发一次，同一张图不重复刷新
  const stamp = `${picked.filename}|${picked.preview}|${index}|${frames.length}`;
  if (node._nkStamp === stamp && Date.now() - (node._nkStampAt || 0) < 1500) return;
  node._nkStamp = stamp;
  node._nkStampAt = Date.now();

  setState(node, {
    filename: picked.filename,
    subfolder: picked.subfolder,
    type: picked.type,
    preview: picked.preview,
    width: Number(incoming.width) || 0,
    height: Number(incoming.height) || 0,
    path: incoming.path || "",
    count: frames.length,
    index,
    all: frames,
    time: Date.now(),
  });

  render(node, true);
}

/* ────────────────────────────── 注册 ────────────────────────────── */

app.registerExtension({
  name: "NK-AIGC.Comfyui.PersistentImageDisplay",

  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE_ID) return;
    const proto = nodeType.prototype;

    const onNodeCreated = proto.onNodeCreated;
    proto.onNodeCreated = function () {
      const result = onNodeCreated?.apply(this, arguments);
      const node = this;

      // 竖图 + 六个控件，默认宽度太窄塞不下说明文字
      if (Array.isArray(node.size) && node.size[0] < 360) {
        node.size[0] = 360;
      }

      const domSupported = typeof node.addDOMWidget === "function";
      const preview = domSupported ? buildDomPreview(node) : null;
      if (!preview) buildCanvasPreview(node);

      addButtons(node);
      hookWidget(node, "预览高度", () => applyHeight(node));
      hookWidget(node, "显示帧序号", () => switchFrame(node));

      // 新版 Vue 节点不会回调 onExecuted，只有全局 executed 事件一定会到，
      // 所以两个入口都挂上（consume 内部做了去重，不会重复刷新）。
      const onExecutedEvent = (event) => {
        const detail = event?.detail || {};
        const id = detail.node ?? detail.display_node;
        if (String(id) !== String(node.id)) return;
        try {
          consume(node, detail.output || detail);
        } catch (err) {
          console.warn("[南光AIGC-持久显示图像] 处理执行结果失败：", err);
        }
      };
      api.addEventListener("executed", onExecutedEvent);

      const onRemoved = node.onRemoved;
      node.onRemoved = function () {
        try {
          api.removeEventListener("executed", onExecutedEvent);
        } catch (_) { /* noop */ }
        return onRemoved?.apply(this, arguments);
      };

      applyHeight(node);
      render(node, false);
      return result;
    };

    const onConfigure = proto.onConfigure;
    proto.onConfigure = function () {
      const result = onConfigure?.apply(this, arguments);
      // properties 在 configure 之后才有值，这里按存档重画一次
      try {
        render(this, false);
        applyHeight(this);
      } catch (err) {
        console.warn("[南光AIGC-持久显示图像] 恢复存档失败：", err);
      }
      return result;
    };

    const onExecuted = proto.onExecuted;
    proto.onExecuted = function (message) {
      const result = onExecuted?.apply(this, arguments);
      try {
        consume(this, message);
      } catch (err) {
        console.warn("[南光AIGC-持久显示图像] 处理执行结果失败：", err);
      }
      return result;
    };

    const onResize = proto.onResize;
    proto.onResize = function () {
      const result = onResize?.apply(this, arguments);
      if (!this._nkBusy) applyHeight(this);
      return result;
    };
  },
});

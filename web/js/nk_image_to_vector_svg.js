// NK-AIGC-Comfyui/web/js/nk_image_to_vector_svg.js
// 南光AIGC-图像转矢量SVG（子节点）前端
//
// 后端 NK_AIGC_ImageToSVG 把生成的 SVG 落到 output/svg（或 temp），
// 用 ui.nk_svg 回传文件名、尺寸、元素数、耗时。
// 这个文件做四件事：
//   1. 在节点里挂一块矢量预览区，直接渲染生成出来的 SVG（浏览器原生渲染，缩放不糊）；
//   2. 底栏显示「尺寸 · 元素数 · token · 耗时」，并给一个复制源码按钮；
//   3. 把上一次的结果写进 node.properties，重开工作流仍然看得到；
//   4. 挂一个模型组件：显示权重是否已驻留显存，并提供「加载模型 / 卸载」按钮。
//
// 改完 Ctrl+F5 刷新浏览器即可，不用重启 ComfyUI。

import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE_ID = "NK_AIGC_ImageToVectorSVG";
const PROP_KEY = "nk_svg_state";
const MIN_H = 160;
const MAX_H = 460;
const FOOT_H = 26;

// 与后端 _温度表 保持一致：切换图像类型时把推荐温度同步到「温度」控件
const TEMP_MAP = {
  "图标/Logo": 0.0,
  "线稿/简笔画": 0.0,
  "图表/CAD": 0.15,
  "插画/海报": 0.45,
  "照片/实景": 0.7,
};

const widgetOf = (node, name) =>
  node.widgets ? node.widgets.find((w) => w.name === name) : null;

const stateOf = (node) => (node.properties && node.properties[PROP_KEY]) || null;

function setState(node, state) {
  node.properties = node.properties || {};
  if (state) node.properties[PROP_KEY] = state;
  else delete node.properties[PROP_KEY];
}

function redraw(node) {
  try {
    if (app?.canvas?.setDirty) app.canvas.setDirty(true, true);
    else if (app?.graph?.setDirtyCanvas) app.graph.setDirtyCanvas(true, true);
  } catch (_) {
    /* noop */
  }
}

// output / temp 目录的文件统一走 /view 路由；带时间戳绕开同名缓存
function viewUrl(item, bust) {
  const query = new URLSearchParams({
    filename: item.filename,
    subfolder: item.subfolder || "",
    type: item.type || "output",
  });
  if (bust) query.set("nk_v", String(Date.now()));
  const path = `/view?${query.toString()}`;
  try {
    return typeof api.apiURL === "function" ? api.apiURL(path) : path;
  } catch (_) {
    return path;
  }
}

function humanSize(bytes) {
  const n = Number(bytes) || 0;
  if (n <= 0) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(2)} MB`;
}

/* ────────────────────────── 模型组件（加载/卸载） ────────────────────────── */

const MODEL_H = 58;

async function modelApi(path, options) {
  if (typeof api.fetchApi === "function") return api.fetchApi(path, options);
  const url = typeof api.apiURL === "function" ? api.apiURL(path) : path;
  return fetch(url, options);
}

function describeModel(state) {
  if (!state) return "状态未知";
  const vram =
    Number(state.vram_free) > 0
      ? `显存 ${Number(state.vram_free).toFixed(1)}GB 可用`
      : "";
  if (state.loaded) {
    const name = String(state.model_dir || "").split(/[\\/]/).filter(Boolean).pop();
    return [`模型已驻留${name ? `：${name}` : ""}`, vram].filter(Boolean).join(" · ");
  }
  if (state.worker) return ["常驻进程已起，模型未加载", vram].filter(Boolean).join(" · ");
  return ["模型未加载", vram].filter(Boolean).join(" · ");
}

function paintModel(node, state) {
  const panel = node._nkModelPanel;
  if (!panel) return;
  const loaded = Boolean(state && state.loaded);
  const worker = Boolean(state && state.worker);
  panel.dot.style.background = loaded
    ? "#3fbf6f"
    : worker
    ? "#e0a33a"
    : "rgba(127,127,127,0.6)";
  panel.text.textContent = describeModel(state);
  panel.text.title = state && state.model_dir ? state.model_dir : "";
  panel.loadBtn.disabled = panel.busy || loaded;
  panel.unloadBtn.disabled = panel.busy || !worker;
  panel.loadBtn.style.opacity = panel.loadBtn.disabled ? "0.45" : "0.9";
  panel.unloadBtn.style.opacity = panel.unloadBtn.disabled ? "0.45" : "0.9";
}

async function refreshModel(node) {
  const panel = node._nkModelPanel;
  if (!panel || panel.busy) return;
  try {
    const resp = await modelApi("/nk_aigc/svg/model/status");
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    paintModel(node, await resp.json());
  } catch (err) {
    panel.text.textContent = "模型状态读取失败（服务端未加载新节点？）";
    panel.text.title = String((err && err.message) || err);
  }
}

async function modelAction(node, action) {
  const panel = node._nkModelPanel;
  if (!panel || panel.busy) return;
  panel.busy = true;
  panel.loadBtn.disabled = true;
  panel.unloadBtn.disabled = true;
  panel.dot.style.background = "#e0a33a";
  panel.text.textContent =
    action === "load" ? "正在加载模型（首次约 1–4 分钟）…" : "正在卸载模型…";

  try {
    const body =
      action === "load"
        ? {
            model: widgetOf(node, "模型来源")?.value || "",
            install: widgetOf(node, "自动安装隔离环境")?.value !== false,
          }
        : {};
    const resp = await modelApi(`/nk_aigc/svg/model/${action}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || data.ok === false) throw new Error(data.error || `HTTP ${resp.status}`);
    paintModel(node, data);
    if (action === "load" && Number(data.load_seconds) > 0) {
      panel.text.title = `本次加载耗时 ${Number(data.load_seconds).toFixed(1)}s`;
    }
  } catch (err) {
    const 文案 = String((err && err.message) || err);
    console.warn("[南光AIGC-图像转矢量SVG] 模型操作失败：", err);
    panel.text.textContent = `${action === "load" ? "加载" : "卸载"}失败：${文案}`;
    panel.text.title = 文案;
    panel.dot.style.background = "#d9534f";
    setTimeout(() => refreshModel(node), 3000);
  } finally {
    panel.busy = false;
    panel.loadBtn.disabled = false;
    panel.unloadBtn.disabled = false;
    if (panel.text.textContent.includes("…")) refreshModel(node);
  }
}

function buildModelPanel(node) {
  const root = document.createElement("div");
  root.style.cssText = [
    "position:relative",
    "width:100%",
    "box-sizing:border-box",
    "padding:2px 3px 0",
    "user-select:none",
    "-webkit-user-select:none",
  ].join(";");

  const row = document.createElement("div");
  row.style.cssText = [
    "display:flex",
    "align-items:center",
    "gap:6px",
    "font-size:11px",
    "line-height:16px",
    "min-height:20px",
  ].join(";");

  const dot = document.createElement("span");
  dot.style.cssText = [
    "flex:0 0 auto",
    "width:7px",
    "height:7px",
    "border-radius:50%",
    "background:rgba(127,127,127,0.6)",
  ].join(";");

  const text = document.createElement("div");
  text.textContent = "模型未加载";
  text.style.cssText = [
    "flex:1 1 auto",
    "white-space:nowrap",
    "overflow:hidden",
    "text-overflow:ellipsis",
    "opacity:0.8",
  ].join(";");

  const mkBtn = (label, title) => {
    const btn = document.createElement("button");
    btn.textContent = label;
    btn.title = title;
    btn.style.cssText = [
      "flex:0 0 auto",
      "padding:1px 8px",
      "border-radius:9px",
      "border:1px solid rgba(127,127,127,0.5)",
      "background:transparent",
      "color:inherit",
      "font-size:11px",
      "line-height:16px",
      "cursor:pointer",
      "opacity:0.9",
    ].join(";");
    btn.addEventListener("pointerdown", (event) => event.stopPropagation());
    return btn;
  };

  const loadBtn = mkBtn("加载模型", "把权重提前放进显存，之后每次执行都不用再等加载");
  const unloadBtn = mkBtn("卸载", "释放权重占用的显存（常驻进程保留）");
  loadBtn.addEventListener("click", (event) => {
    event.stopPropagation();
    modelAction(node, "load");
  });
  unloadBtn.addEventListener("click", (event) => {
    event.stopPropagation();
    modelAction(node, "unload");
  });

  row.append(dot, text, loadBtn, unloadBtn);
  root.append(row);
  root.addEventListener("pointerenter", () => refreshModel(node));

  const widget = node.addDOMWidget("模型", "nk_svg_model", root, {
    serialize: false,
    hideOnZoom: false,
    getValue: () => null,
    setValue: () => {},
    getMinHeight: () => MODEL_H,
    getMaxHeight: () => MODEL_H,
  });
  if (!widget) {
    root.remove();
    return null;
  }
  widget.computeSize = (width) => [width, MODEL_H];
  widget.serialize = false;

  node._nkModelPanel = { root, row, dot, text, loadBtn, unloadBtn, widget, busy: false };
  return node._nkModelPanel;
}

/* ────────────────────────────── 预览面板 ────────────────────────────── */

function buildPanel(node) {
  const root = document.createElement("div");
  root.className = "nk-svg-root";
  root.style.cssText = [
    "position:relative",
    "width:100%",
    "box-sizing:border-box",
    "padding:0 2px",
    "user-select:none",
    "-webkit-user-select:none",
  ].join(";");

  const stage = document.createElement("div");
  stage.style.cssText = [
    "position:relative",
    "width:100%",
    "box-sizing:border-box",
    "border-radius:8px",
    "overflow:hidden",
    // 棋盘格底：SVG 自带透明区域时也能看清边界
    "background-color:rgba(127,127,127,0.10)",
    "background-image:linear-gradient(45deg,rgba(127,127,127,0.16) 25%,transparent 25%,transparent 75%,rgba(127,127,127,0.16) 75%)," +
      "linear-gradient(45deg,rgba(127,127,127,0.16) 25%,transparent 25%,transparent 75%,rgba(127,127,127,0.16) 75%)",
    "background-size:14px 14px",
    "background-position:0 0,7px 7px",
    "box-shadow:inset 0 0 0 1px rgba(127,127,127,0.28)",
  ].join(";");

  const img = document.createElement("img");
  img.alt = "矢量预览";
  img.draggable = false;
  img.decoding = "async";
  img.style.cssText = [
    "display:block",
    "width:100%",
    "height:100%",
    "object-fit:contain",
    "pointer-events:none",
  ].join(";");
  img.style.display = "none";

  const empty = document.createElement("div");
  empty.textContent = "未生成矢量\n连上「图像」并运行后，这里直接显示 SVG 效果";
  empty.style.cssText = [
    "position:absolute",
    "left:0",
    "right:0",
    "top:50%",
    "transform:translateY(-50%)",
    "padding:0 12px",
    "font-size:12px",
    "line-height:1.7",
    "text-align:center",
    "white-space:pre-line",
    "opacity:0.62",
    "pointer-events:none",
  ].join(";");

  stage.append(img, empty);

  const footer = document.createElement("div");
  footer.style.cssText = [
    "display:flex",
    "align-items:center",
    "gap:6px",
    "margin-top:4px",
    "font-size:11px",
    "line-height:1.6",
    "min-height:16px",
    "color:inherit",
    "opacity:0.78",
  ].join(";");

  const info = document.createElement("div");
  info.style.cssText = [
    "flex:1 1 auto",
    "white-space:nowrap",
    "overflow:hidden",
    "text-overflow:ellipsis",
  ].join(";");
  info.textContent = "等待运行";

  const copyBtn = document.createElement("button");
  copyBtn.textContent = "复制源码";
  copyBtn.title = "把当前 SVG 源码复制到剪贴板";
  copyBtn.style.cssText = [
    "flex:0 0 auto",
    "display:none",
    "padding:1px 8px",
    "border-radius:9px",
    "border:1px solid rgba(127,127,127,0.5)",
    "background:transparent",
    "color:inherit",
    "font-size:11px",
    "line-height:16px",
    "cursor:pointer",
    "opacity:0.9",
  ].join(";");
  copyBtn.addEventListener("pointerdown", (event) => event.stopPropagation());
  copyBtn.addEventListener("click", async (event) => {
    event.stopPropagation();
    const state = stateOf(node);
    if (!state || !state.preview) return;
    try {
      const resp = await fetch(viewUrl(state.preview, true));
      const text = await resp.text();
      await navigator.clipboard.writeText(text);
      copyBtn.textContent = "已复制";
      setTimeout(() => (copyBtn.textContent = "复制源码"), 1200);
    } catch (err) {
      console.warn("[南光AIGC-图像转矢量SVG] 复制失败：", err);
      copyBtn.textContent = "复制失败";
      setTimeout(() => (copyBtn.textContent = "复制源码"), 1200);
    }
  });

  footer.append(info, copyBtn);
  root.append(stage, footer);

  const domWidget = node.addDOMWidget("矢量预览", "nk_svg_preview", root, {
    serialize: false,
    hideOnZoom: false,
    getValue: () => null,
    setValue: () => {},
    getMinHeight: () => node._nkSvgH || MIN_H,
    getMaxHeight: () => node._nkSvgH || MIN_H,
  });

  if (!domWidget) {
    root.remove();
    return null;
  }

  node._nkSvgH = MIN_H;
  domWidget.computeSize = (width) => [width, node._nkSvgH || MIN_H];
  domWidget.serialize = false;

  const panel = { root, stage, img, empty, info, copyBtn, widget: domWidget };
  node._nkSvgPanel = panel;
  return panel;
}

// 预览高度：按矢量图宽高比算，限制在 MIN_H–MAX_H，节点不会被撑爆
function layout(node) {
  const panel = node._nkSvgPanel;
  if (!panel) return;
  const state = stateOf(node);
  const width = Math.max(240, (node.size?.[0] || 320) - 16);
  let height = MIN_H;
  if (state && state.width && state.height) {
    height = Math.round((width * Number(state.height)) / Number(state.width));
  }
  height = Math.max(MIN_H, Math.min(MAX_H, height));
  node._nkSvgH = height;
  panel.stage.style.height = `${height}px`;
  redraw(node);
}

function render(node, bust) {
  const panel = node._nkSvgPanel;
  if (!panel) return;
  const state = stateOf(node);

  if (!state || !state.preview) {
    panel.img.style.display = "none";
    panel.empty.style.display = "block";
    panel.info.textContent = "等待运行";
    panel.copyBtn.style.display = "none";
    layout(node);
    return;
  }

  panel.empty.style.display = "none";
  panel.img.style.display = "block";
  panel.img.src = viewUrl(state.preview, bust);
  panel.copyBtn.style.display = "inline-block";

  const parts = [];
  if (state.width && state.height) parts.push(`${state.width}×${state.height}`);
  if (state.elements) parts.push(`${state.elements} 个元素`);
  if (state.tokens) {
    const speed = Number(state.speed) > 0 ? ` · ${Number(state.speed).toFixed(1)} t/s` : "";
    parts.push(`${state.tokens} token${speed}`);
  }
  if (state.elapsed) parts.push(`${Number(state.elapsed).toFixed(1)}s`);
  const size = humanSize(state.bytes);
  if (size) parts.push(size);
  if (state.saved === false) parts.push("未保存文件");
  panel.info.textContent = parts.join(" · ") || "已完成";
  panel.info.title = state.filepath || "";
  layout(node);
}

/* ────────────────────────────── 控件联动 ────────────────────────────── */

function hookWidget(node, name, callback) {
  const widget = widgetOf(node, name);
  if (!widget) return;
  const original = widget.callback;
  widget.callback = function () {
    const result = original?.apply(this, arguments);
    try {
      callback();
    } catch (err) {
      console.warn("[南光AIGC-图像转矢量SVG] 联动失败：", err);
    }
    return result;
  };
}

// 图像类型 → 推荐温度；只在用户切类型时同步，避免覆盖手动微调
function syncTemperature(node) {
  const type = widgetOf(node, "图像类型")?.value;
  const temp = widgetOf(node, "温度");
  if (!temp || !(type in TEMP_MAP)) return;
  temp.value = TEMP_MAP[type];
  redraw(node);
}

/* ────────────────────────────── 结果接收 ────────────────────────────── */

function consume(node, message) {
  const raw = message?.nk_svg ?? message?.output?.nk_svg;
  let incoming = raw;
  if (Array.isArray(incoming)) incoming = incoming[0];
  if (typeof incoming === "string") {
    try {
      incoming = JSON.parse(incoming);
    } catch (_) {
      return;
    }
  }
  if (!incoming || typeof incoming !== "object") return;

  const state = {
    preview: incoming.preview || null,
    filepath: incoming.filepath || "",
    width: Number(incoming.width) || 0,
    height: Number(incoming.height) || 0,
    elements: Number(incoming.elements) || 0,
    bytes: Number(incoming.bytes) || 0,
    elapsed: Number(incoming.elapsed) || 0,
    tokens: Number(incoming.tokens) || 0,
    speed: Number(incoming.speed) || 0,
    early_stop: Boolean(incoming.early_stop),
    saved: incoming.saved !== false,
    time: Number(incoming.time) || Date.now(),
  };
  if (!state.preview) return;

  setState(node, state);
  render(node, true);
  // 一次执行必然把权重灌进了常驻进程，面板状态要跟上
  refreshModel(node);
}

/* ────────────────────────────── 注册 ────────────────────────────── */

app.registerExtension({
  name: "NK-AIGC.Comfyui.ImageToVectorSVG",

  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE_ID) return;
    const proto = nodeType.prototype;

    const onNodeCreated = proto.onNodeCreated;
    proto.onNodeCreated = function () {
      const result = onNodeCreated?.apply(this, arguments);
      const node = this;

      // 立式节点，默认宽度给够，预览才不至于太窄
      if (Array.isArray(node.size) && node.size[0] < 360) {
        node.size[0] = 360;
      }

      buildModelPanel(node);
      buildPanel(node);
      hookWidget(node, "图像类型", () => syncTemperature(node));
      hookWidget(node, "温度", () => redraw(node));
      // 换模型来源后按钮状态要跟着变，顺便刷新一下来源列表
      hookWidget(node, "模型来源", () => refreshModel(node));

      // 新版前端不回调 onExecuted 时，只有全局 executed 事件一定到，两个入口都挂
      const onExecutedEvent = (event) => {
        const detail = event?.detail || {};
        const id = detail.node ?? detail.display_node;
        if (String(id) !== String(node.id)) return;
        try {
          consume(node, detail.output || detail);
        } catch (err) {
          console.warn("[南光AIGC-图像转矢量SVG] 处理执行结果失败：", err);
        }
      };
      api.addEventListener("executed", onExecutedEvent);

      const onRemoved = node.onRemoved;
      node.onRemoved = function () {
        try {
          api.removeEventListener("executed", onExecutedEvent);
        } catch (_) {
          /* noop */
        }
        return onRemoved?.apply(this, arguments);
      };

      layout(node);
      render(node, false);
      refreshModel(node);
      return result;
    };

    const onConfigure = proto.onConfigure;
    proto.onConfigure = function () {
      const result = onConfigure?.apply(this, arguments);
      // properties 要等 configure 之后才有值，这里按存档重画
      try {
        render(this, false);
        layout(this);
        refreshModel(this);
      } catch (err) {
        console.warn("[南光AIGC-图像转矢量SVG] 恢复存档失败：", err);
      }
      return result;
    };

    const onExecuted = proto.onExecuted;
    proto.onExecuted = function (message) {
      const result = onExecuted?.apply(this, arguments);
      try {
        consume(this, message);
      } catch (err) {
        console.warn("[南光AIGC-图像转矢量SVG] 处理执行结果失败：", err);
      }
      return result;
    };

    const onResize = proto.onResize;
    proto.onResize = function () {
      const result = onResize?.apply(this, arguments);
      layout(this);
      return result;
    };
  },
});

// NK-AIGC-Comfyui/web/js/nk_save_svg.js
// 南光AIGC-保存SVG（子节点）前端
//
// 后端 NK_AIGC_SaveSVG 把上游的 SVG 落盘到 output/svg（或 temp），
// 用 ui.nk_saved 回传文件名、尺寸、元素数、体积、PNG 状态。
// 这个文件做三件事：
//   1. 在节点里挂一块预览区，直接渲染存下来的 SVG（浏览器原生渲染，缩放不糊）；
//   2. 底栏显示「文件名 · 尺寸 · 元素数 · 体积」，并给复制路径 / 复制源码两个按钮；
//   3. 把结果写进 node.properties，重开工作流仍然看得到上次的图。
//
// 改完 Ctrl+F5 刷新浏览器即可，不用重启 ComfyUI。

import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE_ID = "NK_AIGC_SaveSVG";
const PROP_KEY = "nk_saved_state";
const MIN_H = 160;
const MAX_H = 460;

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

/* ────────────────────────────── 小按钮 ────────────────────────────── */

function makeButton(text, title) {
  const btn = document.createElement("button");
  btn.textContent = text;
  btn.title = title;
  btn.style.cssText = [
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
  btn.addEventListener("pointerdown", (event) => event.stopPropagation());
  return btn;
}

// 按钮点一下改文案再复原，给一个明确的成功反馈
function flash(btn, text, reset) {
  btn.textContent = text;
  setTimeout(() => (btn.textContent = reset), 1200);
}

/* ────────────────────────────── 面板 ────────────────────────────── */

function buildPanel(node) {
  const root = document.createElement("div");
  root.className = "nk-save-svg-root";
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
  img.alt = "已保存的 SVG";
  img.draggable = false;
  img.decoding = "async";
  img.style.cssText = [
    "display:none",
    "width:100%",
    "height:100%",
    "object-fit:contain",
    "pointer-events:none",
  ].join(";");

  const empty = document.createElement("div");
  empty.textContent = "未保存\n把「南光AIGC-图像转矢量SVG」的输出端 SVG\n连到本节点，运行后这里显示存盘效果";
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

  const pathBtn = makeButton("复制路径", "复制文件的绝对路径到剪贴板");
  pathBtn.addEventListener("click", async (event) => {
    event.stopPropagation();
    const state = stateOf(node);
    if (!state || !state.filepath) return;
    try {
      await navigator.clipboard.writeText(state.filepath);
      flash(pathBtn, "已复制", "复制路径");
    } catch (err) {
      console.warn("[南光AIGC-保存SVG] 复制路径失败：", err);
      flash(pathBtn, "复制失败", "复制路径");
    }
  });

  const copyBtn = makeButton("复制源码", "把当前 SVG 源码复制到剪贴板");
  copyBtn.addEventListener("click", async (event) => {
    event.stopPropagation();
    const state = stateOf(node);
    if (!state || !state.preview) return;
    try {
      const resp = await fetch(viewUrl(state.preview, true));
      const text = await resp.text();
      await navigator.clipboard.writeText(text);
      flash(copyBtn, "已复制", "复制源码");
    } catch (err) {
      console.warn("[南光AIGC-保存SVG] 复制源码失败：", err);
      flash(copyBtn, "复制失败", "复制源码");
    }
  });

  footer.append(info, pathBtn, copyBtn);
  root.append(stage, footer);

  const domWidget = node.addDOMWidget("矢量预览", "nk_saved_preview", root, {
    serialize: false,
    hideOnZoom: false,
    getValue: () => null,
    setValue: () => {},
    getMinHeight: () => node._nkSavedH || MIN_H,
    getMaxHeight: () => node._nkSavedH || MIN_H,
  });

  if (!domWidget) {
    root.remove();
    return null;
  }

  node._nkSavedH = MIN_H;
  domWidget.computeSize = (width) => [width, node._nkSavedH || MIN_H];
  domWidget.serialize = false;

  const panel = { root, stage, img, empty, info, pathBtn, copyBtn, widget: domWidget };
  node._nkSavedPanel = panel;
  return panel;
}

// 预览高度：按矢量图宽高比算，限制在 MIN_H–MAX_H，节点不会被撑爆
function layout(node) {
  const panel = node._nkSavedPanel;
  if (!panel) return;
  const state = stateOf(node);
  const width = Math.max(240, (node.size?.[0] || 340) - 16);
  let height = MIN_H;
  if (state && state.width && state.height) {
    height = Math.round((width * Number(state.height)) / Number(state.width));
  }
  height = Math.max(MIN_H, Math.min(MAX_H, height));
  node._nkSavedH = height;
  panel.stage.style.height = `${height}px`;
  redraw(node);
}

function render(node, bust) {
  const panel = node._nkSavedPanel;
  if (!panel) return;
  const state = stateOf(node);

  if (!state || !state.preview) {
    panel.img.style.display = "none";
    panel.empty.style.display = "block";
    panel.info.textContent = "等待运行";
    panel.info.title = "";
    panel.pathBtn.style.display = "none";
    panel.copyBtn.style.display = "none";
    layout(node);
    return;
  }

  panel.empty.style.display = "none";
  panel.img.style.display = "block";
  panel.img.src = viewUrl(state.preview, bust);
  panel.copyBtn.style.display = "inline-block";
  panel.pathBtn.style.display = state.filepath ? "inline-block" : "none";

  const parts = [];
  if (state.preview.filename) parts.push(state.preview.filename);
  if (state.width && state.height) parts.push(`${state.width}×${state.height}`);
  if (state.elements) parts.push(`${state.elements} 个元素`);
  const size = humanSize(state.bytes);
  if (size) parts.push(size);
  if (state.png) parts.push(`PNG ${humanSize(state.png_bytes) || "已存"}`);
  if (state.png_error) parts.push("PNG 失败");
  if (state.saved === false) parts.push("仅预览未存盘");

  panel.info.textContent = parts.join(" · ") || "已保存";
  panel.info.title = state.png_error
    ? `${state.filepath || state.preview.filename}\n\nPNG 导出失败：\n${state.png_error}`
    : state.filepath || state.preview.filename || "";

  layout(node);
}

/* ────────────────────────────── 结果接收 ────────────────────────────── */

function consume(node, message) {
  const raw = message?.nk_saved ?? message?.output?.nk_saved;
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
  if (!incoming.preview) return;

  const state = {
    preview: incoming.preview,
    filepath: incoming.filepath || "",
    width: Number(incoming.width) || 0,
    height: Number(incoming.height) || 0,
    elements: Number(incoming.elements) || 0,
    bytes: Number(incoming.bytes) || 0,
    elapsed: Number(incoming.elapsed) || 0,
    saved: incoming.saved !== false,
    png: !!incoming.png,
    png_bytes: Number(incoming.png_bytes) || 0,
    png_error: incoming.png_error || "",
    time: Number(incoming.time) || Date.now(),
  };

  setState(node, state);
  render(node, true);
}

/* ────────────────────────────── 注册 ────────────────────────────── */

app.registerExtension({
  name: "NK-AIGC.Comfyui.SaveSVG",

  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE_ID) return;
    const proto = nodeType.prototype;

    const onNodeCreated = proto.onNodeCreated;
    proto.onNodeCreated = function () {
      const result = onNodeCreated?.apply(this, arguments);
      const node = this;

      if (Array.isArray(node.size) && node.size[0] < 340) {
        node.size[0] = 340;
      }

      buildPanel(node);

      // 新版前端不回调 onExecuted 时，只有全局 executed 事件一定到，两个入口都挂
      const onExecutedEvent = (event) => {
        const detail = event?.detail || {};
        const id = detail.node ?? detail.display_node;
        if (String(id) !== String(node.id)) return;
        try {
          consume(node, detail.output || detail);
        } catch (err) {
          console.warn("[南光AIGC-保存SVG] 处理执行结果失败：", err);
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
      return result;
    };

    const onConfigure = proto.onConfigure;
    proto.onConfigure = function () {
      const result = onConfigure?.apply(this, arguments);
      // properties 要等 configure 之后才有值，这里按存档重画
      try {
        render(this, false);
        layout(this);
      } catch (err) {
        console.warn("[南光AIGC-保存SVG] 恢复存档失败：", err);
      }
      return result;
    };

    const onExecuted = proto.onExecuted;
    proto.onExecuted = function (message) {
      const result = onExecuted?.apply(this, arguments);
      try {
        consume(this, message);
      } catch (err) {
        console.warn("[南光AIGC-保存SVG] 处理执行结果失败：", err);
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

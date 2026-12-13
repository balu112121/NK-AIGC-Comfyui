// NK-AIGC-Comfyui/web/js/image_compare_slider.js
// 南光AIGC-图像对比预览（子节点）前端
//
// 后端 NK_AIGC_ImageCompare 把两张图写进 temp，并用 ui.nk_state 回传文件名与尺寸。
// 这个文件负责：
//   1. 在节点里搭一块对比舞台：原图铺底，最终图叠在上面按滑线裁剪；
//   2. 拖动滑线左右擦看，滑线位置同步回「分割线位置」控件并存进工作流；
//   3. 文件名/尺寸/标签写进 node.properties，重开工作流、重启软件都还能看到上次的对比。
//
// 改完只需 Ctrl+F5 刷新浏览器，不用重启 ComfyUI。

import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE_ID = "NK_AIGC_ImageCompare";
const PROP_KEY = "nk_image_compare";
const MIN_H = 120;
const DEFAULT_H = 400;
// 底栏（分辨率 / 比例）高度，参与节点总高计算
const FOOT_H = 24;

const widgetOf = (node, name) =>
  node.widgets ? node.widgets.find((w) => w.name === name) : null;

const stateOf = (node) => (node.properties && node.properties[PROP_KEY]) || null;

function setState(node, state) {
  node.properties = node.properties || {};
  if (state) node.properties[PROP_KEY] = state;
  else delete node.properties[PROP_KEY];
}

function maxPreviewHeight(node) {
  const value = Number(widgetOf(node, "预览高度")?.value);
  if (!Number.isFinite(value) || value <= 0) return DEFAULT_H;
  return Math.max(MIN_H, Math.round(value));
}

function redraw(node) {
  try {
    if (app?.canvas?.setDirty) app.canvas.setDirty(true, true);
    else if (app?.graph?.setDirtyCanvas) app.graph.setDirtyCanvas(true, true);
  } catch (_) {
    /* noop */
  }
}

// temp 目录的图走标准 /view 路由；带时间戳绕开同名缓存
function viewUrl(item, bust) {
  const query = new URLSearchParams({
    filename: item.filename,
    subfolder: item.subfolder || "",
    type: item.type || "temp",
  });
  if (bust) query.set("nk_v", String(Date.now()));
  const path = `/view?${query.toString()}`;
  try {
    return typeof api.apiURL === "function" ? api.apiURL(path) : path;
  } catch (_) {
    return path;
  }
}

/* ────────────────────────────── 面板 ────────────────────────────── */

function buildPanel(node) {
  const root = document.createElement("div");
  root.className = "nk-cmp-root";
  root.style.cssText = [
    "position:relative",
    "width:100%",
    "box-sizing:border-box",
    "padding:0 2px",
    "user-select:none",
    "-webkit-user-select:none",
  ].join(";");

  // 对比舞台：宽高按原图比例算，两张图都铺满这块，比例一致才不会错位
  const stage = document.createElement("div");
  stage.className = "nk-cmp-stage";
  stage.style.cssText = [
    "position:relative",
    "margin:0 auto",
    "overflow:hidden",
    "border-radius:8px",
    "background:rgba(127,127,127,0.14)",
    "box-shadow:inset 0 0 0 1px rgba(127,127,127,0.28)",
    "cursor:ew-resize",
    "touch-action:none",
  ].join(";");

  const imgCss = [
    "position:absolute",
    "left:0",
    "top:0",
    "width:100%",
    "height:100%",
    "object-fit:fill",
    "display:block",
    "pointer-events:none",
  ].join(";");

  const before = document.createElement("img");
  before.alt = "原始图像";
  before.draggable = false;
  before.decoding = "async";
  before.style.cssText = imgCss;

  const after = document.createElement("img");
  after.alt = "最终图像";
  after.draggable = false;
  after.decoding = "async";
  after.style.cssText = `${imgCss};clip-path:inset(0 0 0 50%);`;

  const divider = document.createElement("div");
  divider.style.cssText = [
    "position:absolute",
    "top:0",
    "bottom:0",
    "left:50%",
    "width:2px",
    "margin-left:-1px",
    "background:rgba(255,255,255,0.95)",
    "box-shadow:0 0 0 1px rgba(0,0,0,0.30),0 0 6px rgba(0,0,0,0.30)",
    "pointer-events:none",
    "display:none",
  ].join(";");

  const knob = document.createElement("div");
  knob.textContent = "⇔";
  knob.style.cssText = [
    "position:absolute",
    "top:50%",
    "left:50%",
    "transform:translate(-50%,-50%)",
    "width:26px",
    "height:26px",
    "border-radius:50%",
    "background:rgba(255,255,255,0.96)",
    "color:#333",
    "font-size:13px",
    "line-height:26px",
    "text-align:center",
    "box-shadow:0 1px 5px rgba(0,0,0,0.35)",
  ].join(";");
  divider.appendChild(knob);

  const tagCss = [
    "position:absolute",
    "top:8px",
    "padding:2px 8px",
    "border-radius:10px",
    "font-size:11px",
    "line-height:16px",
    "color:#fff",
    "background:rgba(0,0,0,0.52)",
    "pointer-events:none",
    "white-space:nowrap",
    "max-width:45%",
    "overflow:hidden",
    "text-overflow:ellipsis",
  ].join(";");

  const tagBefore = document.createElement("div");
  tagBefore.style.cssText = `${tagCss};left:8px;`;
  const tagAfter = document.createElement("div");
  tagAfter.style.cssText = `${tagCss};right:8px;`;

  const empty = document.createElement("div");
  empty.textContent = "未接收图像\n接上「原始图像」与「最终图像」并运行后，这里出现滑线对比";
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

  stage.append(before, after, divider, tagBefore, tagAfter, empty);

  const footer = document.createElement("div");
  footer.style.cssText = [
    "font-size:11px",
    "line-height:1.6",
    "text-align:center",
    "margin-top:4px",
    "opacity:0.72",
    "white-space:nowrap",
    "overflow:hidden",
    "text-overflow:ellipsis",
    "color:inherit",
  ].join(";");
  footer.textContent = "等待运行";

  root.append(stage, footer);

  const domWidget = node.addDOMWidget("图像对比", "nk_compare", root, {
    serialize: false,
    hideOnZoom: false,
    getValue: () => null,
    setValue: () => {},
    // 新版前端按这两个回调算控件高度，闭包读实时值，改「预览高度」立刻生效
    getMinHeight: () => node._nkCmpH || DEFAULT_H,
    getMaxHeight: () => node._nkCmpH || DEFAULT_H,
  });

  if (!domWidget) {
    root.remove();
    return null;
  }

  node._nkCmpH = DEFAULT_H;
  domWidget.computeSize = (width) => [width, node._nkCmpH || DEFAULT_H];
  domWidget.serialize = false;

  const panel = {
    root, stage, before, after, divider, tagBefore, tagAfter, empty, footer,
    widget: domWidget,
    dragging: false,
  };
  node._nkCmpPanel = panel;

  /* ── 拖动滑线 ── */

  const setFromEvent = (event) => {
    const rect = stage.getBoundingClientRect();
    if (!rect.width) return;
    const value = (event.clientX - rect.left) / rect.width;
    applySplit(node, value, true);
  };

  stage.addEventListener("pointerdown", (event) => {
    if (event.button !== undefined && event.button !== 0) return;
    panel.dragging = true;
    try {
      stage.setPointerCapture?.(event.pointerId);
    } catch (_) {
      /* noop */
    }
    setFromEvent(event);
    event.preventDefault();
    event.stopPropagation();
  });

  stage.addEventListener("pointermove", (event) => {
    if (!panel.dragging) return;
    setFromEvent(event);
    event.preventDefault();
    event.stopPropagation();
  });

  const endDrag = (event) => {
    panel.dragging = false;
    try {
      stage.releasePointerCapture?.(event.pointerId);
    } catch (_) {
      /* noop */
    }
  };
  stage.addEventListener("pointerup", endDrag);
  stage.addEventListener("pointercancel", endDrag);
  // 极老环境没有指针捕获时，指针移出就收尾，避免滑线粘住
  stage.addEventListener("pointerleave", () => {
    if (!("setPointerCapture" in stage)) panel.dragging = false;
  });

  // 双击回到中线
  stage.addEventListener("dblclick", (event) => {
    applySplit(node, 0.5, true);
    event.preventDefault();
    event.stopPropagation();
  });

  return panel;
}

/* ────────────────────────────── 滑线 ────────────────────────────── */

function applySplit(node, value, fromUser) {
  const panel = node._nkCmpPanel;
  if (!panel) return;

  let v = Number(value);
  if (!Number.isFinite(v)) v = 0.5;
  v = Math.max(0, Math.min(1, v));
  node._nkCmpSplit = v;

  const pct = (v * 100).toFixed(2);
  panel.after.style.clipPath = `inset(0 0 0 ${pct}%)`;
  panel.divider.style.left = `${pct}%`;

  if (fromUser && !node._nkCmpBusy) {
    const w = widgetOf(node, "分割线位置");
    if (w && Math.abs(Number(w.value) - v) > 0.0005) {
      node._nkCmpBusy = true;
      try {
        w.value = Number(v.toFixed(2));
      } finally {
        node._nkCmpBusy = false;
      }
    }
  }
  redraw(node);
}

/* ────────────────────────────── 尺寸 ────────────────────────────── */

function layout(node) {
  const panel = node._nkCmpPanel;
  if (!panel || node._nkCmpBusy) return;

  const state = stateOf(node);
  let w0 = Number(state?.before_width) || Number(panel.before.naturalWidth) || 0;
  let h0 = Number(state?.before_height) || Number(panel.before.naturalHeight) || 0;
  if (w0 <= 0) w0 = 1;
  if (h0 <= 0) h0 = w0;

  const ratio = h0 / w0;
  const faceW = Math.max(160, (node.size?.[0] || 380) - 16);
  const cap = maxPreviewHeight(node);

  let sw = faceW;
  let sh = Math.round(faceW * ratio);
  if (sh > cap) {
    sh = cap;
    sw = Math.round(cap / ratio);
  }
  sh = Math.max(60, sh);
  sw = Math.max(60, sw);

  panel.stage.style.width = `${sw}px`;
  panel.stage.style.height = `${sh}px`;

  const panelH = sh + FOOT_H;
  node._nkCmpH = panelH;
  panel.widget.computeSize = (width) => [width, panelH];

  node._nkCmpBusy = true;
  try {
    const total = node.computeSize ? node.computeSize() : null;
    if (total && Number.isFinite(total[1])) {
      node.setSize([node.size[0], Math.max(total[1], panelH)]);
    }
  } catch (_) {
    /* noop */
  } finally {
    node._nkCmpBusy = false;
  }
  redraw(node);
}

/* ────────────────────────────── 渲染 ────────────────────────────── */

function applyTags(node) {
  const panel = node._nkCmpPanel;
  if (!panel) return;
  const state = stateOf(node) || {};
  const show = state.show_labels !== false;
  const labelB = String(state.before_label ?? "原始图像");
  const labelA = String(state.after_label ?? "最终图像");

  panel.tagBefore.textContent = labelB;
  panel.tagAfter.textContent = labelA;
  // 标签跟着控件走（改了标签文字不用重跑），没有存档时按控件值兜底
  const liveShow = widgetOf(node, "显示标签");
  const visible = liveShow ? !!liveShow.value : show;
  panel.tagBefore.style.display = visible && labelB ? "" : "none";
  panel.tagAfter.style.display = visible && labelA ? "" : "none";
}

function emptyHint(node, text) {
  const panel = node._nkCmpPanel;
  if (!panel) return;
  panel.before.removeAttribute("src");
  panel.after.removeAttribute("src");
  panel.divider.style.display = "none";
  panel.tagBefore.style.display = "none";
  panel.tagAfter.style.display = "none";
  panel.empty.textContent = text;
  panel.empty.style.display = "";
  panel.footer.textContent = "等待运行";
  layout(node);
}

function render(node, bust) {
  const panel = node._nkCmpPanel;
  if (!panel) return;

  const state = stateOf(node);
  if (!state?.before?.filename || !state?.after?.filename) {
    emptyHint(node, "未接收图像\n接上「原始图像」与「最终图像」并运行后，这里出现滑线对比");
    return;
  }

  panel.empty.style.display = "none";
  panel.divider.style.display = "";

  panel.before.onload = () => {
    if (!state.before_width || !state.before_height) {
      state.before_width = panel.before.naturalWidth;
      state.before_height = panel.before.naturalHeight;
      setState(node, state);
      layout(node);
    }
  };
  panel.after.onload = () => {
    if (!state.after_width || !state.after_height) {
      state.after_width = panel.after.naturalWidth;
      state.after_height = panel.after.naturalHeight;
      setState(node, state);
    }
  };

  panel.before.src = viewUrl(state.before, bust);
  panel.after.src = viewUrl(state.after, bust);

  const frames = state.count > 1 ? ` · 第 ${state.index}/${state.count} 帧` : "";
  panel.footer.textContent =
    `${state.before_width}×${state.before_height} → ` +
    `${state.after_width}×${state.after_height} · 比例 ${state.ratio || "—"}` + frames;
  panel.footer.title =
    state.mode === "等比缩放自动对齐"
      ? "预览已按原图比例自动对齐（输出图像未被改动）"
      : "两张图比例一致，滑线对比不会错位";

  applyTags(node);

  // 滑线以控件为准：控件值跟着工作流走，重开后还是上次的位置
  const splitWidget = widgetOf(node, "分割线位置");
  const split = splitWidget ? Number(splitWidget.value) : Number(state.split);
  applySplit(node, Number.isFinite(split) ? split : 0.5, false);

  layout(node);
}

/* ────────────────────────────── 交互绑定 ────────────────────────────── */

function hookWidget(node, name, after) {
  const w = widgetOf(node, name);
  if (!w) return;
  const origin = w.callback;
  w.callback = function (...args) {
    const out = origin?.apply(this, args);
    try {
      after();
    } catch (err) {
      console.warn("[南光AIGC-图像对比预览]", err);
    }
    return out;
  };
}

function switchFrame(node) {
  const state = stateOf(node);
  if (!state || !Array.isArray(state.before_frames) || !state.before_frames.length) return;
  if (!Array.isArray(state.after_frames) || !state.after_frames.length) return;

  const total = Math.min(state.before_frames.length, state.after_frames.length);
  if (total <= 0) return;

  const w = widgetOf(node, "对比帧序号");
  let index = Math.round(Number(w?.value) || 1);
  index = Math.min(Math.max(1, index), total);
  if (w && Number(w.value) !== index) {
    node._nkCmpBusy = true;
    try {
      w.value = index;
    } finally {
      node._nkCmpBusy = false;
    }
  }

  const pickedBefore = state.before_frames[index - 1];
  const pickedAfter = state.after_frames[index - 1];
  if (!pickedBefore || !pickedAfter) return;

  setState(node, { ...state, before: pickedBefore, after: pickedAfter, index });
  render(node, true);
}

/* ────────────────────────────── 结果接手 ────────────────────────────── */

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

function consume(node, message) {
  const payload = message || {};
  const ui = payload.ui && typeof payload.ui === "object" ? payload.ui : payload;
  const incoming = parseState(ui);
  if (!incoming?.before?.filename || !incoming?.after?.filename) return;

  // onExecuted 与全局 executed 事件可能都触发一次，同一组图不重复刷新
  const stamp = `${incoming.before.filename}|${incoming.after.filename}|${incoming.time}`;
  if (node._nkCmpStamp === stamp) return;
  node._nkCmpStamp = stamp;

  setState(node, {
    before: incoming.before,
    after: incoming.after,
    before_frames: incoming.before_frames || [incoming.before],
    after_frames: incoming.after_frames || [incoming.after],
    count: Number(incoming.count) || 1,
    index: Number(incoming.index) || 1,
    before_width: Number(incoming.before_width) || 0,
    before_height: Number(incoming.before_height) || 0,
    after_width: Number(incoming.after_width) || 0,
    after_height: Number(incoming.after_height) || 0,
    ratio: incoming.ratio || "",
    show_labels: incoming.show_labels !== false,
    before_label: incoming.before_label ?? "原始图像",
    after_label: incoming.after_label ?? "最终图像",
    mode: incoming.mode || "",
    time: Number(incoming.time) || Date.now(),
  });

  // 帧序号与滑线以本次运行为准回写到控件，工作流存下来就是这次的状态
  const frameWidget = widgetOf(node, "对比帧序号");
  if (frameWidget && Number(incoming.index) > 1) frameWidget.value = Number(incoming.index);

  render(node, true);
}

/* ────────────────────────────── 注册 ────────────────────────────── */

app.registerExtension({
  name: "NK-AIGC.Comfyui.ImageCompare",

  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE_ID) return;
    const proto = nodeType.prototype;

    const onNodeCreated = proto.onNodeCreated;
    proto.onNodeCreated = function () {
      const result = onNodeCreated?.apply(this, arguments);
      const node = this;

      // 立式节点 + 长标签，默认宽度不够，给个舒服的初始宽
      if (Array.isArray(node.size) && node.size[0] < 380) {
        node.size[0] = 380;
      }

      buildPanel(node);
      applySplit(node, Number(widgetOf(node, "分割线位置")?.value) || 0.5, false);

      hookWidget(node, "预览高度", () => layout(node));
      hookWidget(node, "显示标签", () => applyTags(node));
      hookWidget(node, "原始标签", () => applyTags(node));
      hookWidget(node, "最终标签", () => applyTags(node));
      hookWidget(node, "对比帧序号", () => switchFrame(node));
      hookWidget(node, "分割线位置", () => {
        if (node._nkCmpBusy) return;
        applySplit(node, Number(widgetOf(node, "分割线位置")?.value) || 0.5, false);
      });

      // 新版前端不回调 onExecuted 时，只有全局 executed 事件一定到，两个入口都挂
      const onExecutedEvent = (event) => {
        const detail = event?.detail || {};
        const id = detail.node ?? detail.display_node;
        if (String(id) !== String(node.id)) return;
        try {
          consume(node, detail.output || detail);
        } catch (err) {
          console.warn("[南光AIGC-图像对比预览] 处理执行结果失败：", err);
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
        console.warn("[南光AIGC-图像对比预览] 恢复存档失败：", err);
      }
      return result;
    };

    const onExecuted = proto.onExecuted;
    proto.onExecuted = function (message) {
      const result = onExecuted?.apply(this, arguments);
      try {
        consume(this, message);
      } catch (err) {
        console.warn("[南光AIGC-图像对比预览] 处理执行结果失败：", err);
      }
      return result;
    };

    const onResize = proto.onResize;
    proto.onResize = function () {
      const result = onResize?.apply(this, arguments);
      if (!this._nkCmpBusy) layout(this);
      return result;
    };
  },
});

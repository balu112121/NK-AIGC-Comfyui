// NK-AIGC-Comfyui/web/js/image_resolution_calculator.js
// 南光AIGC-图像分辨率计算 - 前端增强（修复版）

import { app } from "../../scripts/app.js";

const RATIO_MAP = {
  "16:9": [16, 9], "9:16": [9, 16],
  "4:3":  [4, 3],  "3:4":  [3, 4],
  "1:1":  [1, 1],
  "21:9": [21, 9], "9:21": [9, 21],
  "3:2":  [3, 2],  "2:3":  [2, 3],
};

function findWidget(node, name) {
  return node?.widgets?.find((w) => w.name === name);
}

function calcValue(ratio, mode, size) {
  const [rw, rh] = RATIO_MAP[ratio] || [1, 1];
  const s = Math.max(1, Number(size) || 1);
  if (mode === "由宽求高") return Math.max(1, Math.round(s * rh / rw));
  return Math.max(1, Math.round(s * rw / rh));
}

// 强制重绘工具
function redraw() {
  try {
    if (app?.canvas?.setDirty) app.canvas.setDirty(true, true);
    else if (app?.graph?.setDirtyCanvas) app.graph.setDirtyCanvas(true, true);
  } catch (_) { /* noop */ }
}

app.registerExtension({
  name: "NK-AIGC.Comfyui.ImageResolutionCalculator",

  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== "NK_AIGC_ImageResolutionCalculator") return;

    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const r = onNodeCreated?.apply(this, arguments);
      const node = this;

      // ── 1) 计算结果预览 widget（只展示，不参与序列化） ──
      let previewWidget = node.addWidget("text", "计算结果", "—", () => {});
      if (previewWidget) {
        previewWidget.serialize = false;
        // 不使用 disabled，避免某些版本不绘制；
        // 改用 onInput 拦截，仅允许点击但阻止输入值改变。
        previewWidget.onInput = function () { return false; };
      }

      // ── 2) 计算函数 ──
      const doCalc = () => {
        try {
          const ratio = findWidget(node, "比例选择")?.value;
          const mode  = findWidget(node, "计算方式")?.value;
          const size  = findWidget(node, "自定义尺寸")?.value;

          const result = calcValue(ratio, mode, size);

          console.log("[NK-AIGC] 开始计算 =>", { ratio, mode, size, result });

          if (previewWidget) previewWidget.value = String(result);
          redraw();
        } catch (e) {
          console.error("[NK-AIGC] 计算异常：", e);
        }
      };

      // ── 3) 开始计算按钮（value 用字符串，避免 null 触发问题） ──
      const btn = node.addWidget("button", "开始计算", "计算", doCalc);
      if (btn) {
        btn.serialize = false;
        // 部分版本需显式绑定；显式绑定覆盖内部默认行为
        btn.callback = doCalc;
      }

      // ── 4) 首次渲染时计算一次，让预览立即显示初始值 ──
      doCalc();

      // ── 5) 等一帧后再确保节点尺寸足够，避免按钮被裁掉 ──
      requestAnimationFrame(() => {
        try {
          const need = node.computeSize?.() || [280, 200];
          const w = Math.max(node.size?.[0] || 0, need[0] || 280, 280);
          const h = Math.max(node.size?.[1] || 0, need[1] || 200);
          node.size = [w, h];
          redraw();
        } catch (_) { /* noop */ }
      });

      return r;
    };

    // ── 6) 加载已有工作流时，重新计算预览 ──
    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function (info) {
      const r = onConfigure?.apply(this, arguments);
      const node = this;
      setTimeout(() => {
        try {
          const ratio = findWidget(node, "比例选择")?.value;
          const mode  = findWidget(node, "计算方式")?.value;
          const size  = findWidget(node, "自定义尺寸")?.value;
          const previewWidget = findWidget(node, "计算结果");
          if (previewWidget) {
            previewWidget.value = String(calcValue(ratio, mode, size));
          }
          redraw();
        } catch (_) { /* noop */ }
      }, 100);
      return r;
    };
  },
});
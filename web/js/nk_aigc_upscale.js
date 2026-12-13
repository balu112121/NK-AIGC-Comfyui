// NK-AIGC-Comfyui 前端扩展
// 位置必须是 web/js/ 下，且根 __init__.py 里导出 WEB_DIRECTORY = "./web"
// 改完只需 Ctrl+F5 刷新浏览器，不用重启 ComfyUI。
//
// 这里只做锦上添花的交互，五个节点即使没有这个文件也能正常跑：
//   南光AIGC-超分模型加载  -> 「刷新模型列表」按钮
//   南光AIGC-超分规格计算  -> 三个成品规格速填按钮
//   南光AIGC-16bit存盘     -> 显示最近落盘的文件名

import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const LOADER_ID = "NK_AIGC_UpScaleModelLoader";
const PLAN_ID = "NK_AIGC_UpScalePlan";
const SAVE_ID = "NK_AIGC_SavePrint";

// 常用成品规格，按国内影棚/画册的常规交付来定
const PRESETS = [
  { label: "画册 A4", cm: 29.7, dpi: 300 },
  { label: "展陈 60cm", cm: 60, dpi: 300 },
  { label: "大幅 100cm", cm: 100, dpi: 240 },
];

function findWidget(node, name) {
  return (node.widgets || []).find((w) => w.name === name);
}

function setValue(node, name, value) {
  const w = findWidget(node, name);
  if (!w) return false;
  const values = w.options && w.options.values;
  if (Array.isArray(values) && typeof value === "string" && !values.includes(value)) {
    return false;
  }
  w.value = value;
  return true;
}

app.registerExtension({
  name: "NK-AIGC.Upscale",

  async beforeRegisterNodeDef(nodeType, nodeData) {
    // ---------- 1) 模型加载：刷新列表 ----------
    if (nodeData.name === LOADER_ID) {
      const onNodeCreated = nodeType.prototype.onNodeCreated;
      nodeType.prototype.onNodeCreated = function () {
        const r = onNodeCreated && onNodeCreated.apply(this, arguments);

        this.addWidget("button", "刷新模型列表", null, async () => {
          try {
            const res = await api.fetchApi(`/object_info/${LOADER_ID}`);
            if (!res || !res.ok) throw new Error(`HTTP ${res && res.status}`);
            const data = await res.json();
            const list =
              data &&
              data[LOADER_ID] &&
              data[LOADER_ID].input &&
              data[LOADER_ID].input.required &&
              data[LOADER_ID].input.required.model_name &&
              data[LOADER_ID].input.required.model_name[0];

            const w = findWidget(this, "model_name");
            if (!Array.isArray(list) || !w) return;
            w.options = w.options || {};
            w.options.values = list;
            if (!list.includes(w.value)) w.value = list[0];
            app.graph.setDirtyCanvas(true, true);
            console.log(`[南光AIGC-超分模型加载] 模型列表已刷新，共 ${list.length} 个`);
          } catch (err) {
            console.warn("[南光AIGC-超分模型加载] 刷新失败：", err);
          }
        });

        return r;
      };
      return;
    }

    // ---------- 2) 规格计算：成品尺寸速填 ----------
    if (nodeData.name === PLAN_ID) {
      const onNodeCreated = nodeType.prototype.onNodeCreated;
      nodeType.prototype.onNodeCreated = function () {
        const r = onNodeCreated && onNodeCreated.apply(this, arguments);

        for (const p of PRESETS) {
          this.addWidget("button", p.label, null, () => {
            setValue(this, "mode", "按长边厘米");
            setValue(this, "long_edge_cm", p.cm);
            setValue(this, "dpi", p.dpi);
            app.graph.setDirtyCanvas(true, true);
          });
        }

        return r;
      };
      return;
    }

    // ---------- 3) 16bit 存盘：显示最近输出 ----------
    if (nodeData.name === SAVE_ID) {
      const onNodeCreated = nodeType.prototype.onNodeCreated;
      nodeType.prototype.onNodeCreated = function () {
        const r = onNodeCreated && onNodeCreated.apply(this, arguments);

        const info = this.addWidget("text", "最近输出", "", () => {});
        info.serialize = false; // 不写进工作流，避免每次保存都变
        info.disabled = true;

        return r;
      };

      const onExecuted = nodeType.prototype.onExecuted;
      nodeType.prototype.onExecuted = function (message) {
        const r = onExecuted && onExecuted.apply(this, arguments);

        const payload = message || {};
        const ui = payload.ui || payload;
        const info = findWidget(this, "最近输出");
        if (info && ui && Array.isArray(ui.images) && ui.images.length) {
          const f = ui.images[0];
          info.value = `${f.filename}  (${f.subfolder || "."})`;
          app.graph.setDirtyCanvas(true, true);
        }
        return r;
      };
    }
  },
});

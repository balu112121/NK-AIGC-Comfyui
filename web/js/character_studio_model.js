// NK-AIGC-Comfyui/web/js/character_studio_model.js
// 南光AIGC-AI角色合成台 · 模特 —— 前端增强（原生节点，不做任何自绘）
//
// 界面完全交给 ComfyUI 原生控件：不隐藏控件、不覆盖 node.color / bgcolor，
// 浅色 / 深色主题都跟着前端走。这里只做两件原生范围内的小事：
//
//   1. 把「正向提示词 / 负向提示词」两个原生多行框撑到能写字的正常高度；
//   2. 右键菜单「刷新模型列表」——往 models/checkpoints、text_encoders、vae、
//      loras 里丢了新文件又不想重启时，重新拉一次 /object_info 换掉下拉选项，
//      原选择还在就保留。
// 任何一步失败都只打一条 warn，绝不改动节点本身。

import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE_NAME = "NK_AIGC_CharacterStudioModel";

// 需要撑高的多行提示词框
const PROMPT_WIDGETS = ["正向提示词", "负向提示词"];
const PROMPT_HEIGHT = 92; // 约四行半，够写一段完整描述

// 需要刷新的下拉控件（顺序无关，找不到就跳过）
const COMBO_WIDGETS = ["模型文件", "CLIP文件", "VAE文件", "LoRA"];

function asObject(defs) {
  if (!defs) return null;
  if (defs instanceof Map) return Object.fromEntries(defs);
  return typeof defs === "object" ? defs : null;
}

function findWidget(node, name) {
  return (node.widgets || []).find((w) => w && w.name === name);
}

// ── 1. 提示词框高度 ─────────────────────────────────────────
function tunePromptHeight(node) {
  for (const name of PROMPT_WIDGETS) {
    const widget = findWidget(node, name);
    if (!widget || widget.__nkHeightTuned) continue;

    const original = widget.computeSize;
    widget.computeSize = function (width) {
      let size = null;
      try {
        size = typeof original === "function" ? original.call(this, width) : null;
      } catch (e) {
        size = null;
      }
      const w = Array.isArray(size) && size.length ? size[0] : width;
      const h = Array.isArray(size) && size.length ? size[1] : 24;
      return [w, Math.max(h, PROMPT_HEIGHT)];
    };
    widget.__nkHeightTuned = true;
  }
}

async function loadDefs() {
  // 优先走前端缓存接口；拿不到再退回裸接口
  try {
    if (api && typeof api.getNodeDefs === "function") {
      const defs = asObject(await api.getNodeDefs());
      if (defs && defs[NODE_NAME]) return defs;
    }
  } catch (e) {
    /* 继续走下面的兜底 */
  }
  const resp = await fetch("/object_info", { cache: "no-store" });
  if (!resp.ok) throw new Error("HTTP " + resp.status);
  return asObject(await resp.json());
}

// ── 2. 刷新模型列表 ─────────────────────────────────────────
async function refreshModelLists(node) {
  const defs = await loadDefs();
  const required =
    defs && defs[NODE_NAME] && defs[NODE_NAME].input
      ? defs[NODE_NAME].input.required || {}
      : {};

  let updated = 0;
  let reset = 0;

  for (const name of COMBO_WIDGETS) {
    const widget = findWidget(node, name);
    if (!widget) continue;

    const spec = required[name];
    const values = spec && Array.isArray(spec[0]) ? spec[0] : null;
    if (!values || !values.length) continue;

    widget.options = widget.options || {};
    widget.options.values = values;
    updated += 1;

    // 原来的选择还在就留着，被删掉了就退到第一项
    if (!values.includes(widget.value)) {
      widget.value = values[0];
      reset += 1;
    }
  }

  node.setDirtyCanvas?.(true, true);
  app.canvas?.setDirty?.(true, true);
  console.log(
    `[南光AIGC-角色合成台·模特] 模型列表已刷新：更新 ${updated} 个下拉` +
      (reset ? `，${reset} 个原选项已不存在，已退回第一项` : "")
  );
  return { updated, reset };
}

app.registerExtension({
  name: "NK.AIGC.CharacterStudioModel",

  async nodeCreated(node) {
    try {
      if (node.comfyClass !== NODE_NAME && node.type !== NODE_NAME) return;
      tunePromptHeight(node);
    } catch (e) {
      console.warn("[南光AIGC-角色合成台·模特] 提示词框高度调整失败（不影响使用）", e);
    }
  },

  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE_NAME) return;

    // 只加右键菜单项，别的都不碰
    const getExtraMenuOptions = nodeType.prototype.getExtraMenuOptions;
    nodeType.prototype.getExtraMenuOptions = function (canvas, options) {
      const base = getExtraMenuOptions?.apply(this, arguments);
      try {
        if (Array.isArray(options)) {
          options.push({
            content: "刷新模型列表",
            callback: () => {
              refreshModelLists(this).catch((e) =>
                console.warn("[南光AIGC-角色合成台·模特] 刷新失败（不影响使用）", e)
              );
            },
          });
        }
      } catch (e) {
        console.warn("[南光AIGC-角色合成台·模特] 右键菜单挂载失败（不影响使用）", e);
      }
      return base;
    };
  },
});

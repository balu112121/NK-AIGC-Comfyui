// NK-AIGC-Comfyui/web/js/character_sheet_prompt.js
// 南光AIGC-角色设定图提示词 · 终极稳定防挤压版

import { app } from "../../scripts/app.js";

const POSITIVE_FIELDS = [
  "画面属性", "画面比例", "人物基础特征", "妆容细节", "皮肤质感",
  "发型结构", "发饰细节", "首饰配饰", "服装制式", "服装配色",
  "纹样工艺", "面料质感", "服装结构细节", "人物姿态", "背景环境",
  "布光光影", "镜头与画质", "风格调性",
];

const NEGATIVE_FIELDS = [
  "人物崩坏", "肢体缺陷", "发型发饰问题", "服装崩坏",
  "背景干扰", "光影问题", "画质与风格", "其他负面",
];

const NODE_PANELS = new WeakMap();
const FIXED_WIDTH = 480;

// ── 通用工具 ─────────────────────────────────────
function readField(node, name) {
  const w = node.widgets?.find((x) => x.name === name);
  return w ? String(w.value ?? "").trim() : "";
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
  );
}

// ── 预览弹窗 ─────────────────────────────────────
function showPreviewDialog(result) {
  document.querySelectorAll(".nk-cs-preview").forEach((el) => el.remove());

  const dialog = document.createElement("div");
  dialog.className = "nk-cs-preview";
  dialog.style.cssText = `
    position: fixed; top: 50%; left: 50%; transform: translate(-50%, -50%);
    width: min(820px, 94vw); max-height: 84vh; overflow: auto;
    background: #1e1e1e; color: #e0e0e0; border: 1px solid #444;
    border-radius: 10px; padding: 20px; z-index: 99999;
    box-shadow: 0 10px 40px rgba(0,0,0,0.75); font-family: system-ui, sans-serif;
  `;

  dialog.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px">
      <h3 style="margin:0;color:#4fc3f7">🎲 生成结果预览</h3>
      <button id="nk-cs-close" style="background:#444;color:#fff;border:none;padding:5px 14px;border-radius:6px;cursor:pointer">关闭</button>
    </div>
    <div style="margin-bottom:12px">
      <div style="font-weight:600;color:#81c784;margin-bottom:6px">✅ 正向提示词</div>
      <textarea readonly style="width:100%;min-height:160px;background:#2a2a2a;color:#e0e0e0;border:1px solid #444;border-radius:6px;padding:8px;font-family:monospace;font-size:12px;box-sizing:border-box">${escapeHtml(result.positive || "（未填写）")}</textarea>
    </div>
    <div>
      <div style="font-weight:600;color:#ef9a9a;margin-bottom:6px">❌ 负向提示词</div>
      <textarea readonly style="width:100%;min-height:160px;background:#2a2a2a;color:#e0e0e0;border:1px solid #444;border-radius:6px;padding:8px;font-family:monospace;font-size:12px;box-sizing:border-box">${escapeHtml(result.negative || "（未填写）")}</textarea>
    </div>
  `;

  document.body.appendChild(dialog);
  dialog.querySelector("#nk-cs-close").onclick = () => dialog.remove();
}

// ── 核心 UI 构建 ─────────────────────────────────
function createTextField(node, name, isPositive) {
  const wrap = document.createElement("div");
  wrap.style.cssText = "margin-bottom: 8px;";

  const label = document.createElement("div");
  label.textContent = name;
  label.style.cssText = `
    font-size: 12px; font-weight: bold; margin-bottom: 3px;
    color: ${isPositive ? "#a5d6a7" : "#ef9a9a"};
  `;

  const ta = document.createElement("textarea");
  ta.dataset.field = name;
  ta.style.cssText = `
    width: 100%; min-height: 54px; resize: vertical;
    background: #1a1a1a; color: #e0e0e0; border: 1px solid #444;
    border-radius: 4px; padding: 6px; font-size: 12px;
    font-family: ui-monospace, Consolas, monospace; box-sizing: border-box;
    outline: none; transition: border-color 0.2s;
  `;
  
  ta.addEventListener("focus", () => ta.style.borderColor = "#4fc3f7");
  ta.addEventListener("blur", () => ta.style.borderColor = "#444");

  const w = node.widgets.find((x) => x.name === name);
  if (w) ta.value = String(w.value ?? "");

  ta.addEventListener("input", () => {
    const widget = node.widgets.find((x) => x.name === name);
    if (widget) {
      widget.value = ta.value;
      widget.callback?.(ta.value);
    }
  });

  wrap.appendChild(label);
  wrap.appendChild(ta);
  return wrap;
}

function createCollapsiblePanel(node, title, color, fields, isPositive) {
  const container = document.createElement("div");
  container.style.cssText = `
    margin-bottom: 6px; border: 1px solid #444; border-radius: 6px;
    overflow: hidden; background: #2a2a2a; width: 100%; box-sizing: border-box;
  `;

  const header = document.createElement("div");
  header.style.cssText = `
    cursor: pointer; padding: 8px 12px; background: #333;
    font-weight: bold; color: ${color}; user-select: none;
    font-size: 13px; display: flex; align-items: center;
  `;
  
  let isOpen = false;
  const updateHeader = () => {
    header.innerHTML = isOpen 
      ? `▼ ${title}（${fields.length} 项 · 点击折叠）` 
      : `▶ ${title}（${fields.length} 项 · 点击展开）`;
  };
  updateHeader();

  const body = document.createElement("div");
  body.style.cssText = `
    padding: 10px; background: #222; 
    max-height: 280px; overflow-y: auto; display: none;
  `;
  
  const styleEl = document.createElement("style");
  styleEl.innerHTML = `
    .nk-scroll-container::-webkit-scrollbar { width: 8px; }
    .nk-scroll-container::-webkit-scrollbar-track { background: #1a1a1a; border-radius: 4px; }
    .nk-scroll-container::-webkit-scrollbar-thumb { background: #555; border-radius: 4px; }
    .nk-scroll-container::-webkit-scrollbar-thumb:hover { background: #777; }
  `;
  body.classList.add("nk-scroll-container");
  body.appendChild(styleEl);

  for (const name of fields) {
    body.appendChild(createTextField(node, name, isPositive));
  }

  header.addEventListener("click", () => {
    isOpen = !isOpen;
    body.style.display = isOpen ? "block" : "none";
    updateHeader();
    
    if (node._updateSize) {
        node._updateSize();
        setTimeout(() => node._updateSize(), 10);
        setTimeout(() => node._updateSize(), 50);
    }
  });

  container.appendChild(header);
  container.appendChild(body);
  return container;
}

function setupPanel(node) {
  for (const name of [...POSITIVE_FIELDS, ...NEGATIVE_FIELDS]) {
    const w = node.widgets?.find((x) => x.name === name);
    if (w) {
      w.type = "hidden";
      w.computeSize = () => [0, 0];
      w.draw = () => {};
    }
  }

  const panelEl = document.createElement("div");
  panelEl.style.cssText = `
    padding: 0 10px 10px 10px; 
    font-family: system-ui, sans-serif; 
    background: transparent; 
    box-sizing: border-box; 
    width: ${FIXED_WIDTH - 20}px; 
  `;

  const posPanel = createCollapsiblePanel(node, "✅ 正向提示词", "#81c784", POSITIVE_FIELDS, true);
  const negPanel = createCollapsiblePanel(node, "❌ 负向提示词", "#ef9a9a", NEGATIVE_FIELDS, false);

  panelEl.appendChild(posPanel);
  panelEl.appendChild(negPanel);

  // ── 底部按钮组（使用绝对不可被破坏的 Grid 布局） ──
  const btnContainer = document.createElement("div");
  btnContainer.style.cssText = "display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-top: 4px; width: 100%; height: 40px; box-sizing: border-box;";

  // 1. 生成按钮
  const genBtn = document.createElement("button");
  genBtn.textContent = "🎲 一键生成";
  genBtn.style.cssText = `
    width: 100% !important; height: 100% !important; padding: 0 !important;
    background: #4fc3f7 !important; color: #000 !important;
    border: none !important; border-radius: 6px !important; 
    cursor: pointer !important; font-weight: bold !important;
    font-size: 14px !important; box-sizing: border-box !important;
    display: block !important; line-height: 40px !important;
  `;
  genBtn.addEventListener("mouseenter", () => genBtn.style.background = "#29b6f6 !important");
  genBtn.addEventListener("mouseleave", () => genBtn.style.background = "#4fc3f7 !important");
  
  genBtn.addEventListener("click", () => {
    const posParts = [];
    const negParts = [];
    POSITIVE_FIELDS.forEach((name) => {
      const v = readField(node, name);
      if (v) posParts.push(`${name}｜${v}`);
    });
    NEGATIVE_FIELDS.forEach((name) => {
      const v = readField(node, name);
      if (v) negParts.push(`${name}｜${v}`);
    });

    if (posParts.length === 0 && negParts.length === 0) {
      alert("⚠️ 请先至少填写一个维度的内容。");
      return;
    }
    showPreviewDialog({ positive: posParts.join("，"), negative: negParts.join("，") });
  });

  // 2. 清空按钮
  const clearBtn = document.createElement("button");
  clearBtn.textContent = "🗑️ 清空预设";
  clearBtn.style.cssText = `
    width: 100% !important; height: 100% !important; padding: 0 !important;
    background: #ef5350 !important; color: #fff !important;
    border: none !important; border-radius: 6px !important; 
    cursor: pointer !important; font-weight: bold !important;
    font-size: 14px !important; box-sizing: border-box !important;
    display: block !important; line-height: 40px !important;
  `;
  clearBtn.addEventListener("mouseenter", () => clearBtn.style.background = "#d32f2f !important");
  clearBtn.addEventListener("mouseleave", () => clearBtn.style.background = "#ef5350 !important");

  clearBtn.addEventListener("click", () => {
    if (!confirm("⚠️ 确定要清空所有维度的预设内容吗？")) return;
    
    const allFields = [...POSITIVE_FIELDS, ...NEGATIVE_FIELDS];
    allFields.forEach((name) => {
      const ta = panelEl.querySelector(`textarea[data-field="${name}"]`);
      const w = node.widgets.find((x) => x.name === name);
      if (ta) ta.value = "";
      if (w) {
        w.value = "";
        w.callback?.("");
      }
    });
  });

  btnContainer.appendChild(genBtn);
  btnContainer.appendChild(clearBtn);
  panelEl.appendChild(btnContainer);

  const panelWidget = node.addDOMWidget("nk_cs_panel", "NKCharacterSheetPanel", panelEl, {
    serialize: false,
    hideOnZoom: false,
  });

  panelWidget.computeSize = function(width) {
    return [FIXED_WIDTH - 20, panelEl.offsetHeight || 150]; 
  };

  NODE_PANELS.set(node, panelEl);

  node._updateSize = function() {
    const titleHeight = LiteGraph.NODE_TITLE_HEIGHT || 30;
    const outputsHeight = this.outputs && this.outputs.length > 0 
        ? this.outputs.length * (LiteGraph.NODE_SLOT_HEIGHT || 20) + 10 
        : 0;
    
    const domHeight = panelEl.offsetHeight || 150;
    let targetHeight = titleHeight + outputsHeight + domHeight + 10;
    targetHeight = Math.max(targetHeight, 260);

    this.setSize([FIXED_WIDTH, targetHeight]);
    this.setDirtyCanvas(true, true);
  };

  node.computeSize = function(out) {
    const titleHeight = LiteGraph.NODE_TITLE_HEIGHT || 30;
    const outputsHeight = this.outputs && this.outputs.length > 0 
        ? this.outputs.length * (LiteGraph.NODE_SLOT_HEIGHT || 20) + 10 
        : 0;
    const domHeight = panelEl.offsetHeight || 150;
    
    let h = titleHeight + outputsHeight + domHeight + 10;
    h = Math.max(h, 260); 
    
    if (out) {
        out[0] = FIXED_WIDTH;
        out[1] = h;
        return out;
    }
    return [FIXED_WIDTH, h];
  };

  node.onResize = function(size) {
    if (Math.abs(size[0] - FIXED_WIDTH) > 2) {
      this.size[0] = FIXED_WIDTH;
    }
    const requiredHeight = this.computeSize()[1];
    if (size[1] > requiredHeight + 2) {
       this.size[1] = requiredHeight;
    }
  };

  requestAnimationFrame(() => {
    node._updateSize();
  });
}

function syncFromWidgets(node) {
  const panelEl = NODE_PANELS.get(node);
  if (!panelEl) return;
  for (const name of [...POSITIVE_FIELDS, ...NEGATIVE_FIELDS]) {
    const ta = panelEl.querySelector(`textarea[data-field="${name}"]`);
    const w = node.widgets?.find((x) => x.name === name);
    if (ta && w) ta.value = String(w.value ?? "");
  }
  requestAnimationFrame(() => {
    if (node._updateSize) node._updateSize();
  });
}

app.registerExtension({
  name: "NK.AIGC.CharacterSheetPrompt",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== "NK_AIGC_CharacterSheetPrompt") return;

    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      onNodeCreated?.apply(this, arguments);
      setupPanel(this);
    };

    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function (info) {
      onConfigure?.apply(this, arguments);
      setTimeout(() => syncFromWidgets(this), 100);
    };
  },
});
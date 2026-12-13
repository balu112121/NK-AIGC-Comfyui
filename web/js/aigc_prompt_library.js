// NK-AIGC-Comfyui/web/js/aigc_prompt_library.js

import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

app.registerExtension({
  name: "NK.AIGC.PromptLibrary",

  async beforeRegisterNodeDef(nodeType, nodeData, app) {
    if (nodeData.name !== "NK_AIGC_PromptLibrary") return;

    // ── 保存当前节点提示词到后端的辅助函数 ──────────────
    async function savePromptsToBackend(node) {
      const posWidget = node.widgets?.find(w => w.name === "正向提示词");
      const negWidget = node.widgets?.find(w => w.name === "负向提示词");
      if (!posWidget || !negWidget) return;

      try {
        const resp = await api.fetchApi("/nk_aigc/save_prompt_library", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            positive: posWidget.value || "",
            negative: negWidget.value || "",
          }),
        });
        const data = await resp.json();
        if (data.success) {
          node.setDirtyCanvas(true, true);
        } else {
          console.warn("[NK-AIGC] 保存提示词失败:", data.error);
        }
      } catch (e) {
        console.warn("[NK-AIGC] 保存提示词请求异常:", e);
      }
    }

    // ── 保存原始 onNodeCreated（如果存在） ────────────────
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const r = onNodeCreated?.apply(this, arguments);

      // 添加「保存提示词到库」按钮
      this.addWidget("button", "💾 保存提示词到库", null, () => {
        savePromptsToBackend(this);
      }, { serialize: false });

      return r;
    };

    // ── 监听 optional 输入「文本」的连接变化，实现自动填充 ──
    const onConnectionsChange = nodeType.prototype.onConnectionsChange;
    nodeType.prototype.onConnectionsChange = function (
      type, index, connected, link_info, input
    ) {
      const r = onConnectionsChange?.apply(this, arguments);

      // 只处理输入侧（type === 1）的 optional 文本输入
      if (type === 1 && connected && input?.name === "文本") {
        const posWidget = this.widgets?.find(w => w.name === "正向提示词");
        if (!posWidget) return;

        // 链接到的上游节点输出
        const upstream = this.getInputNode(index);
        if (upstream && upstream.outputs?.[link_info?.origin_slot]?.value) {
          posWidget.value = String(upstream.outputs[link_info.origin_slot].value);
          this.setDirtyCanvas(true, true);
        }
      }

      return r;
    };
  },
});
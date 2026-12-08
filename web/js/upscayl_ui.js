// NK-AIGC-Comfyui/web/js/upscayl_ui.js

import { app } from "../../../scripts/app.js";

const NODE_TYPE = "NK_Upscayl";

app.registerExtension({
    name: "NK.AIGC.Upscayl",
    async beforeRegisterNodeDef(nodeType, nodeData, app) {
        if (nodeData.name !== NODE_TYPE) return;

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const result = onNodeCreated?.apply(this, arguments);

            const tip = document.createElement("div");
            tip.textContent = "引擎：realesrgan-ncnn-vulkan · 4× 超分 · 支持图像/视频";
            tip.style.cssText =
                "font-size:10px;color:#888;padding:2px 8px;pointer-events:none;user-select:none;white-space:nowrap;";
            this.addDOMWidget("nk_upscayl_tip", "info", tip, { serialize: false });

            const modelWidget = this.widgets?.find((w) => w.name === "模型");
            if (modelWidget) {
                const origCallback = modelWidget.callback;
                modelWidget.callback = function (value) {
                    if (value?.includes("anime")) {
                        tip.textContent = "动漫模型 · 线条与色块优化 · 4× 超分 · 支持图像/视频";
                    } else {
                        tip.textContent = "照片模型 · 纹理与细节修复 · 4× 超分 · 支持图像/视频";
                    }
                    return origCallback?.apply(this, arguments);
                };
            }

            return result;
        };
    },
});
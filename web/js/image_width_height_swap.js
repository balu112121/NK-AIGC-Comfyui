// NK-AIGC-Comfyui/web/js/image_width_height_swap.js
// 南光AIGC-图像宽高互换 · 前端交互脚本

import { app } from "../../scripts/app.js";

const NODE_CLASS = "NK_AIGC_ImageWidthHeightSwap";

app.registerExtension({
    name: "NK.AIGC.ImageWidthHeightSwap",

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_CLASS) return;

        // ── 节点创建后注入 UI ──────────────────────────────
        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const r = onNodeCreated ? onNodeCreated.apply(this, arguments) : undefined;
            const node = this;

            const findWidget = (name) =>
                node.widgets?.find((w) => w && w.name === name);

            const widthWidget = findWidget("width");
            const heightWidget = findWidget("height");
            const disableSwapWidget = findWidget("disable_swap");

            // 中文标签
            if (widthWidget) widthWidget.label = "宽度 (width)";
            if (heightWidget) heightWidget.label = "高度 (height)";
            if (disableSwapWidget) disableSwapWidget.label = "允许互换开关";

            // ── 开关按钮：一键切换“允许 / 禁止互换” ───────
            const toggleBtn = node.addWidget(
                "button",
                "🔄 切换允许/禁止互换",
                null,
                () => {
                    if (!disableSwapWidget) return;
                    disableSwapWidget.value = !disableSwapWidget.value;
                    if (typeof disableSwapWidget.callback === "function") {
                        disableSwapWidget.callback(disableSwapWidget.value);
                    }
                    node.setDirtyCanvas?.(true, true);
                    app.graph?.setDirtyCanvas?.(true, true);
                }
            );
            if (toggleBtn) toggleBtn.serialize = false;

            // ── 按钮：手动互换输入宽高值 ────────────────
            const swapInputsBtn = node.addWidget(
                "button",
                "↔️ 一键互换输入宽高",
                null,
                () => {
                    if (!widthWidget || !heightWidget) return;
                    const w = widthWidget.value;
                    const h = heightWidget.value;
                    widthWidget.value = h;
                    heightWidget.value = w;
                    if (typeof widthWidget.callback === "function") {
                        widthWidget.callback(widthWidget.value);
                    }
                    if (typeof heightWidget.callback === "function") {
                        heightWidget.callback(heightWidget.value);
                    }
                    node.setDirtyCanvas?.(true, true);
                    app.graph?.setDirtyCanvas?.(true, true);
                }
            );
            if (swapInputsBtn) swapInputsBtn.serialize = false;

            // 初始尺寸
            if (!node.size || node.size[0] < 320) {
                node.setSize?.([320, Math.max(node.size?.[1] || 0, 160)]);
            }

            return r;
        };
    },
});
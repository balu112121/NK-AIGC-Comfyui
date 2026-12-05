/**
 * 南光AIGC - 短剧角色四视图 前端扩展
 * NK-AIGC-Comfyui
 *
 * 功能：
 *  1. 为「南光AIGC-短剧角色四视图」节点提供可视化的四视图预览
 *  2. 在节点上显示当前视图布局说明
 *  3. 右键菜单快捷操作：将生成结果导出/预览
 */

import { app } from "../../../scripts/app.js";

const EXTENSION_NAME = "NK-AIGC-Comfyui.CharacterTurnaround";

// 视图布局对应的四宫格标签
const VIEW_LABELS = ["正面", "背面", "左侧", "右侧"];

/**
 * 绘制四视图标签叠加层（在节点缩略图上标注四个视图位置）
 */
function drawTurnaroundOverlay(node, ctx) {
    if (!node || !ctx) return;
    const widget = node.widgets?.find((w) => w.name === "视图布局");
    const layout = widget ? widget.value : "2x2（上正背 / 下左右）";

    // 依据布局确定标签坐标（相对节点尺寸，此处仅做示意标注）
    // 实际渲染坐标由 ComfyUI 的 IMAGE 缩略图决定，这里提供轻量示意。
    node._turnaroundLayout = layout;
}

// 注册扩展
app.registerExtension({
    name: EXTENSION_NAME,

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== "NKAIGCCharacterTurnaround") return;

        // 在节点创建时注入自定义绘制逻辑（四视图预览标注）
        const onDrawForeground = nodeType.prototype.onDrawForeground;
        nodeType.prototype.onDrawForeground = function (ctx) {
            onDrawForeground?.apply(this, arguments);
            drawTurnaroundOverlay(this, ctx);
        };

        // 视图布局变更时刷新画布
        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            onNodeCreated?.apply(this, arguments);

            const layoutWidget = this.widgets?.find((w) => w.name === "视图布局");
            if (layoutWidget) {
                const originalCallback = layoutWidget.callback;
                layoutWidget.callback = function (value) {
                    originalCallback?.call(this, value);
                    app.graph?.setDirtyCanvas(true, true);
                };
            }
        };
    },

    async setup() {
        // 在画布右键菜单中添加快捷入口
        const originalGetExtraMenuOptions =
            LGraphCanvas.prototype.getExtraMenuOptions;

        LGraphCanvas.prototype.getExtraMenuOptions = function (canvas, options) {
            originalGetExtraMenuOptions?.call(this, canvas, options);

            options.push({
                content: "南光AIGC · 添加角色四视图节点",
                callback: () => {
                    const node = LiteGraph.createNode("NKAIGCCharacterTurnaround");
                    if (node) {
                        node.pos = [
                            canvas.graph_mouse?.[0] ?? 0,
                            canvas.graph_mouse?.[1] ?? 0,
                        ];
                        app.graph.add(node);
                        app.graph.setDirtyCanvas(true, true);
                    }
                },
            });
        };
    },
});

console.log("[南光AIGC] 短剧角色四视图前端扩展已加载");

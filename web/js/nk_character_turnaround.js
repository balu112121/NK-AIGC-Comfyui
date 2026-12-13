/**
 * 南光AIGC - 短剧角色四视图 前端扩展
 * NK-AIGC-Comfyui
 *
 * 功能：
 *  1. 构图参考方式变更时刷新画布
 *  2. 「随机种子」按钮：点击后自动生成随机数填入「种子」
 *  3. 右键菜单快捷添加节点
 *
 * 节点为「模型/CLIP/VAE 全内置」的单节点图生图管线，
 * 无需外部连线即可生成角色四视图。
 */

import { app } from "../../../scripts/app.js";

const EXTENSION_NAME = "NK-AIGC-Comfyui.CharacterTurnaround";

app.registerExtension({
    name: EXTENSION_NAME,

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== "NKAIGCCharacterTurnaround") return;

        // 构图参考方式变更时刷新画布
        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            onNodeCreated?.apply(this, arguments);

            const refModeWidget = this.widgets?.find((w) => w.name === "构图参考方式");
            if (refModeWidget) {
                const originalCallback = refModeWidget.callback;
                refModeWidget.callback = function (value) {
                    originalCallback?.call(this, value);
                    app.graph?.setDirtyCanvas(true, true);
                };
            }

            // 调整提示词输入框高度，提升可读性
            for (const w of this.widgets || []) {
                if (w.type === "multiline" || w.options?.multiline) {
                    w.height = Math.max(w.height || 80, 80);
                }
            }

            // 在「种子」下方插入「随机种子」按钮，点击后自动填随机数
            const widgets = this.widgets || [];
            const seedIndex = widgets.findIndex((w) => w.name === "种子");
            if (seedIndex >= 0 && !widgets.some((w) => w.name === "随机种子")) {
                const randomSeedWidget = this.addWidget(
                    "button",
                    "随机种子",
                    "🎲",
                    () => {
                        const seedWidget = this.widgets?.find((w) => w.name === "种子");
                        if (seedWidget) {
                            // 生成 0 ~ 2^53-1 的安全随机整数，写入种子
                            seedWidget.value = Math.floor(Math.random() * Number.MAX_SAFE_INTEGER);
                            app.graph?.setDirtyCanvas(true, true);
                        }
                    }
                );
                // addWidget 默认加到末尾，移到「种子」后面（若种子有 control_after_generate 则再往后一位）
                const btnIndex = widgets.indexOf(randomSeedWidget);
                if (btnIndex > seedIndex + 1) {
                    widgets.splice(btnIndex, 1);
                    // 跳过种子紧跟的 control_after_generate 辅助控件
                    let insertAt = seedIndex + 1;
                    while (insertAt < widgets.length && widgets[insertAt]?.name === "control_after_generate") {
                        insertAt++;
                    }
                    widgets.splice(insertAt, 0, randomSeedWidget);
                }
            }
        };
    },

    async setup() {
        // 在画布右键菜单中添加快捷入口
        // LiteGraph 在 ComfyUI 前端环境中为全局变量
        const LGraphCanvas = globalThis.LGraphCanvas;
        const LiteGraph = globalThis.LiteGraph;
        if (!LGraphCanvas || !LiteGraph) return;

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

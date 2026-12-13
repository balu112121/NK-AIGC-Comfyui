/**
 * 南光AIGC - 移除背景(RMBG3.0) 前端扩展
 * NK-AIGC-Comfyui
 *
 * 完全照抄已验证可用的「南光AIGC-图像转矢量SVG」节点模式：
 *  1. 顶层 nodeCreated(node) 单钩子，取消静音 mode=0
 *  2. 追加「随机种子」按钮（一次）
 *  3. 画布右键菜单快捷添加节点
 * 不干预控件布局、不 setSize、不做多时机 hook / 巡检 / 诊断角标。
 *
 * 控件显示由后端 INPUT_TYPES 决定：全部参数已放在 required，
 * 新版 Vue 前端会把 required 的 STRING/FLOAT/INT 正常渲染为 widget。
 */
import { app } from "../../../scripts/app.js";

const NODE_ID = "NK_AIGC_RMBG3_RemoveBackground";

/** 在「种子」控件后插入一次性随机按钮 */
const addSeedButton = (node) => {
    const names = (node.widgets || []).map((w) => w.name);
    if (names.includes("随机种子")) return;
    const seedIndex = names.indexOf("种子");
    const button = node.addWidget("button", "随机种子", "🎲", () => {
        const seed = (node.widgets || []).find((w) => w.name === "种子");
        if (seed) {
            seed.value = Math.floor(Math.random() * Number.MAX_SAFE_INTEGER);
            app.graph?.setDirtyCanvas(true, true);
        }
    });
    // 把按钮挪到「种子」之后（control_after_generate 之后再插）
    const all = node.widgets || [];
    const bi = all.indexOf(button);
    if (seedIndex >= 0 && bi > seedIndex + 1) {
        all.splice(bi, 1);
        let at = seedIndex + 1;
        while (at < all.length && all[at]?.name === "control_after_generate") at++;
        all.splice(at, 0, button);
    }
};

app.registerExtension({
    name: "NK-AIGC-Comfyui.RMBG3RemoveBackground",

    // 只用 nodeCreated 一个时机，与 SVG 节点一致，避免多 hook 互相覆盖
    nodeCreated(node) {
        if (node?.comfyClass !== NODE_ID && node?.type !== NODE_ID) return;

        // 取消静音/跳过：0 = ALWAYS，让标题灰点和淡化文字恢复
        if (node.mode !== 0) node.mode = 0;

        addSeedButton(node);
    },

    setup() {
        const LGraphCanvas = globalThis.LGraphCanvas;
        const LiteGraph = globalThis.LiteGraph;
        if (!LGraphCanvas || !LiteGraph) return;

        const original = LGraphCanvas.prototype.getExtraMenuOptions;
        LGraphCanvas.prototype.getExtraMenuOptions = function (canvas, options) {
            original?.call(this, canvas, options);
            options.push({
                content: "南光AIGC · 添加移除背景(RMBG3.0)节点",
                callback: () => {
                    const node = LiteGraph.createNode(NODE_ID);
                    if (!node) return;
                    node.pos = [canvas.graph_mouse?.[0] ?? 0, canvas.graph_mouse?.[1] ?? 0];
                    app.graph.add(node);
                    app.graph.setDirtyCanvas(true, true);
                },
            });
        };
    },
});

console.log("[南光AIGC] 移除背景(RMBG3.0)前端扩展已加载");

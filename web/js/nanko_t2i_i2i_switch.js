import { app } from "/scripts/app.js";

// =============================================================================
// 南光AIGC-文生图/图生图(切换) · 前端
//
// 后端有一个 BOOLEAN 开关 mode（label_on「图生图」/ label_off「文生图」），
// 这里在节点标题右侧画一个状态徽标，让当前处于哪种模式一目了然。
// 开关本身用原生 toggle widget 即可，无需额外控件。
// =============================================================================

const NODE = "NK_T2I_I2I_Switch";

function readMode(node) {
    const w = node?.widgets?.find((x) => x.name === "mode");
    return w ? !!w.value : true;
}

app.registerExtension({
    name: "Nanko.T2I_I2I_Switch",
    rh: { type: "nodes", nodes: [NODE] },
    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE) return;

        const prevDraw = nodeType.prototype.onDrawForeground;
        nodeType.prototype.onDrawForeground = function (ctx) {
            if (prevDraw) prevDraw.apply(this, arguments);
            if (this.flags?.collapsed) return;
            const mode = readMode(this);
            const th = (window.LiteGraph && window.LiteGraph.NODE_TITLE_HEIGHT) || 30;
            ctx.save();
            ctx.font = "10px Arial, sans-serif";
            ctx.textAlign = "right";
            ctx.textBaseline = "middle";
            ctx.fillStyle = mode ? "#8fd9a8" : "#e5b06a";
            ctx.fillText(mode ? "图生图" : "文生图", this.size[0] - 10, -th / 2);
            ctx.restore();
        };
    },
});

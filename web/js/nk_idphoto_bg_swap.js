// web/js/nk_idphoto_bg_swap.js
import { app } from "../../scripts/app.js";

const PRESET_HEX = {
    "白底": "#ffffff",
    "红底": "#ff0000",
    "印刷蓝": "#438edb",
    "深蓝": "#1a3a6b",
    "浅蓝": "#a8d4f0",
    "灰底": "#c0c0c0",
};

function resolveHex(node) {
    const modeWidget = node.widgets?.find((w) => w.name === "bg_mode");
    const presetWidget = node.widgets?.find((w) => w.name === "bg_preset");
    const customWidget = node.widgets?.find((w) => w.name === "bg_custom_color");
    if (!modeWidget) return "#438edb";
    if (modeWidget.value === "自定义颜色") {
        return customWidget?.value || "#438edb";
    }
    return PRESET_HEX[presetWidget?.value] || "#438edb";
}

app.registerExtension({
    name: "NK.AIGC.IDPhotoBackgroundSwap",
    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== "NK_AIGC_IDPhotoBackgroundSwap") return;

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            onNodeCreated?.apply(this, arguments);
            const node = this;

            // ── 背景色预览条 ──
            const preview = node.addWidget("text", "当前背景色预览", "", () => {});
            preview.disabled = true;

            // ── 尺寸信息（运行后由 onExecuted 填充）──
            const sizeWidget = node.addWidget(
                "text",
                "图像尺寸（运行后显示）",
                "—",
                () => {}
            );
            sizeWidget.disabled = true;

            const updatePreview = () => {
                const hex = resolveHex(node);
                preview.value = hex.toUpperCase();
                preview.draw = (ctx, node, widgetWidth, y, widgetHeight) => {
                    const margin = 10;
                    const boxW = Math.min(80, widgetWidth - 120);
                    ctx.fillStyle = hex;
                    ctx.strokeStyle = "#555";
                    ctx.lineWidth = 1;
                    ctx.beginPath();
                    if (ctx.roundRect) {
                        ctx.roundRect(margin, y + 4, boxW, widgetHeight - 8, 4);
                    } else {
                        ctx.rect(margin, y + 4, boxW, widgetHeight - 8);
                    }
                    ctx.fill();
                    ctx.stroke();
                    ctx.fillStyle = "#ccc";
                    ctx.font = "12px sans-serif";
                    ctx.textAlign = "left";
                    ctx.textBaseline = "middle";
                    ctx.fillText(hex.toUpperCase(), margin + boxW + 8, y + widgetHeight / 2);
                };
                node.setDirtyCanvas(true, true);
            };

            ["bg_mode", "bg_preset", "bg_custom_color"].forEach((name) => {
                const w = node.widgets?.find((x) => x.name === name);
                if (w) {
                    const orig = w.callback;
                    w.callback = function () {
                        orig?.apply(this, arguments);
                        updatePreview();
                    };
                }
            });

            // ── 监听运行结果，刷新尺寸显示 ──
            const origOnExecuted = node.onExecuted;
            node.onExecuted = function (message) {
                origOnExecuted?.apply(this, arguments);
                const w = Array.isArray(message?.width) ? message.width[0] : undefined;
                const h = Array.isArray(message?.height) ? message.height[0] : undefined;
                if (Number.isFinite(w) && Number.isFinite(h)) {
                    sizeWidget.value = `${w} × ${h}（输出与原图同尺寸）`;
                    node.setDirtyCanvas(true, true);
                }
            };

            updatePreview();
        };
    },
});
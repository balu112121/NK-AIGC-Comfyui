// web/js/nk_doubao_image_parser.js
import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE_ID = "NK_AIGC_DoubaoImageParser";
const TEST_ROUTE = "/nk_aigc/doubao/test_key";

app.registerExtension({
    name: "NK.AIGC.DoubaoImageParser",

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_ID) return;

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const result = onNodeCreated?.apply(this, arguments);
            const node = this;

            const apiKeyWidget = node.widgets?.find((w) => w.name === "API Key");
            if (!apiKeyWidget) return result;

            // 什么都不要动，把渲染完全交给 ComfyUI 原生的 password 机制！
            
            // ── 「🔌 测试 Key」按钮 ──
            const testWidget = node.addWidget("button", "🔌 测试 Key", null, async () => {
                const key = (apiKeyWidget.value || "").trim();
                if (!key) {
                    node._nk_key_status = { ok: false, msg: "请先在上方输入 API Key" };
                    node.setDirtyCanvas(true, true);
                    return;
                }
                
                testWidget.name = "⏳ 测试中…";
                testWidget.disabled = true;
                node.setDirtyCanvas(true, true);

                try {
                    const resp = await api.fetchApi(TEST_ROUTE, {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ api_key: key }),
                    });
                    const data = await resp.json();
                    if (resp.ok && data.ok) {
                        node._nk_key_status = { ok: true, msg: `✅ Key 有效（模型：${data.sample_model || "..."}）` };
                    } else {
                        node._nk_key_status = { ok: false, msg: `❌ ${data.error || "Key 无效"}` };
                    }
                } catch (e) {
                    node._nk_key_status = { ok: false, msg: `❌ 请求失败：${e.message}` };
                } finally {
                    testWidget.name = "🔌 测试 Key";
                    testWidget.disabled = false;
                    node.setDirtyCanvas(true, true);
                }
            });
            testWidget.serialize = false;

            // 调整节点尺寸（预留底部预览框）
            const baseSize = node.computeSize();
            node.setSize([Math.max(baseSize[0], 340), baseSize[1] + 64 + 22 + 20]);

            return result;
        };

        // ── 执行完成接收 text ──
        const onExecuted = nodeType.prototype.onExecuted;
        nodeType.prototype.onExecuted = function (message) {
            const result = onExecuted?.apply(this, arguments);
            const text = message?.text?.[0];
            if (typeof text === "string" && text.length) {
                this._nk_preview_text = text;
                this.setDirtyCanvas(true, true);
            }
            return result;
        };

        // ── 绘制底部文本预览和状态 ──
        const onDrawForeground = nodeType.prototype.onDrawForeground;
        nodeType.prototype.onDrawForeground = function (ctx) {
            const result = onDrawForeground?.apply(this, arguments);
            const margin = 10;
            const nodeW = this.size[0];
            const nodeH = this.size[1];

            const roundRect = (x, y, w, h, r) => {
                if (typeof ctx.roundRect === "function") {
                    ctx.beginPath();
                    ctx.roundRect(x, y, w, h, r);
                } else {
                    ctx.beginPath();
                    ctx.rect(x, y, w, h);
                }
            };

            const text = this._nk_preview_text;
            if (text) {
                const y = nodeH - 64 - 22 - margin;
                ctx.save();
                ctx.fillStyle = "rgba(0,0,0,0.35)";
                roundRect(margin, y, nodeW - margin * 2, 64, 6);
                ctx.fill();

                ctx.fillStyle = "#dcdcdc";
                ctx.font = "12px monospace";
                ctx.textBaseline = "top";
                const clipped = text.length > 180 ? text.slice(0, 180) + "…" : text;
                const maxW = nodeW - margin * 2 - 16;
                const lines = wrapText(ctx, clipped, maxW, 3);
                lines.forEach((line, i) => {
                    ctx.fillText(line, margin + 8, y + 8 + i * 18, maxW);
                });
                ctx.restore();
            }

            const status = this._nk_key_status;
            if (status) {
                ctx.save();
                ctx.fillStyle = status.ok ? "#7fdc7f" : "#ff8a8a";
                ctx.font = "12px monospace";
                ctx.textBaseline = "bottom";
                ctx.fillText(status.msg, margin, nodeH - 6, nodeW - margin * 2);
                ctx.restore();
            }

            return result;
        };
    },
});

function wrapText(ctx, text, maxWidth, maxLines) {
    const lines = [];
    let current = "";
    for (const ch of text) {
        const test = current + ch;
        if (ctx.measureText(test).width > maxWidth && current) {
            lines.push(current);
            current = ch;
            if (lines.length >= maxLines) return lines;
        } else {
            current = test;
        }
    }
    if (current) lines.push(current);
    return lines.slice(0, maxLines);
}
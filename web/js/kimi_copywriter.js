// NK-AIGC-Comfyui/web/js/kimi_copywriter.js

import { app } from "../../scripts/app.js";

const NODE_NAME = "NKAIGCKimiCopywriter";
const IMAGE_PREFIX = "图像"; // 主插槽名
const MAX_IMAGES = 10;

// 匹配「图像N」(N≥1)，不匹配主插槽「图像」
const IMAGE_NUM_RE = new RegExp(`^${IMAGE_PREFIX}(\\d+)$`);

app.registerExtension({
    name: "NK.AIGC.KimiCopywriter",

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_NAME) return;

        // ── 节点创建：移除所有「图像1」～「图像10」，仅保留「图像」 ──
        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const result = onNodeCreated?.apply(this, arguments);

            // API 密钥改为密码框
            const apiWidget = this.widgets?.find((w) => w.name === "API密钥");
            if (apiWidget?.inputEl) {
                apiWidget.inputEl.type = "password";
                apiWidget.inputEl.placeholder = "sk-...";
            }

            // 倒序移除 图像1～图像10
            for (let i = MAX_IMAGES; i >= 1; i--) {
                const idx = this.inputs?.findIndex(
                    (input) => input.name === `${IMAGE_PREFIX}${i}`
                );
                if (idx !== undefined && idx >= 0) {
                    this.removeInput(idx);
                }
            }

            return result;
        };

        // ── 连接变化：级联显示 / 隐藏 ──
        const onConnectionsChange = nodeType.prototype.onConnectionsChange;
        nodeType.prototype.onConnectionsChange = function (
            type,
            slot,
            connected,
            link_info,
            output_info
        ) {
            const result = onConnectionsChange?.apply(this, arguments);

            if (type !== 1) return result; // 1 = INPUT 插槽

            const currentInput = this.inputs?.[slot];
            if (!currentInput) return result;
            const inputName = currentInput.name;

            // ── 主插槽「图像」变化 ──
            if (inputName === IMAGE_PREFIX) {
                if (connected) {
                    // 连接主图像 → 显示「图像1」
                    if (!this.inputs.some((i) => i.name === `${IMAGE_PREFIX}1`)) {
                        this.addInput(`${IMAGE_PREFIX}1`, "IMAGE");
                    }
                } else {
                    // 断开主图像 → 隐藏「图像1」～「图像10」
                    for (let i = MAX_IMAGES; i >= 1; i--) {
                        const idx = this.inputs?.findIndex(
                            (input) => input.name === `${IMAGE_PREFIX}${i}`
                        );
                        if (idx !== undefined && idx >= 0) {
                            this.removeInput(idx);
                        }
                    }
                }
                return result;
            }

            // ── 动态插槽「图像N」变化 ──
            const match = inputName?.match(IMAGE_NUM_RE);
            if (!match) return result;
            const currentIndex = parseInt(match[1], 10);

            if (connected && currentIndex < MAX_IMAGES) {
                // 连接「图像N」→ 显示「图像N+1」
                const nextName = `${IMAGE_PREFIX}${currentIndex + 1}`;
                if (!this.inputs.some((i) => i.name === nextName)) {
                    this.addInput(nextName, "IMAGE");
                }
            } else if (!connected) {
                // 断开「图像N」→ 隐藏「图像N+1」～「图像10」
                for (let i = MAX_IMAGES; i > currentIndex; i--) {
                    const idx = this.inputs?.findIndex(
                        (input) => input.name === `${IMAGE_PREFIX}${i}`
                    );
                    if (idx !== undefined && idx >= 0) {
                        this.removeInput(idx);
                    }
                }
            }

            return result;
        };
    },
});
// web/js/glm_assistant.js
import { app } from "../../scripts/app.js";

const NODE_CLASS = "NK_AIGC_GLM_Assistant";

const INPUT_GROUPS = {
    image: { max: 10, prefix: "image", type: "IMAGE", labelBase: "图像" },
    video: { max: 5,  prefix: "video", type: "STRING", labelBase: "视频" },
    file:  { max: 5,  prefix: "file",  type: "STRING", labelBase: "文件" },
};

app.registerExtension({
    name: "NK.AIGC.GLM.Assistant",
    async beforeRegisterNodeDef(nodeType, nodeData, app) {
        if (nodeData.name !== NODE_CLASS) return;

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const r = onNodeCreated?.apply(this, arguments);
            this.ensureSlot("image");
            this.ensureSlot("video");
            this.ensureSlot("file");
            return r;
        };

        nodeType.prototype.ensureSlot = function (groupKey) {
            const cfg = INPUT_GROUPS[groupKey];
            const groupInputs = (this.inputs || []).filter(
                inp => inp.name === cfg.prefix || (inp.name && inp.name.startsWith(cfg.prefix + "_"))
            );

            if (groupInputs.length === 0) {
                const slotName = cfg.prefix;
                if (!this.inputs.find(i => i.name === slotName)) {
                    this.addInput(slotName, cfg.type);
                    const newInput = this.inputs.find(i => i.name === slotName);
                    if (newInput) newInput.label = cfg.labelBase;
                }
                return;
            }

            const lastInput = groupInputs[groupInputs.length - 1];
            if (lastInput.link && groupInputs.length <= cfg.max) {
                const nextIdx = groupInputs.length;
                const slotName = `${cfg.prefix}_${nextIdx}`;
                
                if (!this.inputs.find(i => i.name === slotName)) {
                    this.addInput(slotName, cfg.type);
                    const newInput = this.inputs.find(i => i.name === slotName);
                    if (newInput) newInput.label = `${cfg.labelBase}${nextIdx}`;
                }
            }
        };

        const onConnectionsChange = nodeType.prototype.onConnectionsChange;
        nodeType.prototype.onConnectionsChange = function (type, index, connected, link_info, input, output) {
            const r = onConnectionsChange?.apply(this, arguments);
            if (type !== 1 || !input || !input.name) return r;

            for (const [groupKey, cfg] of Object.entries(INPUT_GROUPS)) {
                if (input.name === cfg.prefix || input.name.startsWith(cfg.prefix + "_")) {
                    if (connected) {
                        this.ensureSlot(groupKey);
                    } else {
                        this.cleanupSlots(groupKey);
                    }
                    break;
                }
            }
            return r;
        };

        nodeType.prototype.cleanupSlots = function (groupKey) {
            const cfg = INPUT_GROUPS[groupKey];
            const groupInputs = (this.inputs || []).filter(
                inp => inp.name === cfg.prefix || (inp.name && inp.name.startsWith(cfg.prefix + "_"))
            );

            for (let i = groupInputs.length - 1; i >= 0; i--) {
                const inp = groupInputs[i];
                if (inp.name === cfg.prefix) continue;
                if (!inp.link) {
                    const actualIndex = this.inputs.indexOf(inp);
                    if (actualIndex !== -1) {
                        this.removeInput(actualIndex);
                    }
                } else {
                    break;
                }
            }
            this.ensureSlot(groupKey);
        };
    }
});
// NK-AIGC-Comfyui/web/js/z_image_turbo.js

import { app } from "../../scripts/app.js";

app.registerExtension({
    name: "NK.AIGC.ZImageTurbo.Localization",
    async beforeRegisterNodeDef(nodeType, nodeData, app) {
        if (nodeData.name !== "NK_AIGC_ZImageTurbo") return;

        const originalOnNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            if (originalOnNodeCreated) originalOnNodeCreated.apply(this, arguments);

            // 输入标签中文化
            const inputLabels = {
                prompt: "提示词",
                api_key: "API密钥",
                aspect_ratio: "比例",
                num_images: "张数",
            };
            for (const input of this.inputs || []) {
                if (inputLabels[input.name]) input.label = inputLabels[input.name];
            }

            // 输出标签中文化
            for (const output of this.outputs || []) {
                if (output.name === "IMAGE") output.label = "图像";
            }

            // 节点标题中文化
            this.title = "南光AIGC-Z-Image-Turbo图像";
        };
    },
});
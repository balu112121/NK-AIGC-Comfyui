// NK-AIGC-Comfyui/web/js/upscale_image_node.js

import { app } from "../../scripts/app.js";

app.registerExtension({
    name: "NK.AIGC.UpscaleImageNode",

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== "NK_UpscaleImageNode") return;

        // 中文组件标签
        const widgetLabels = {
            upscale_model_name: "超分模型",
            steps: "采样步数",
            cfg: "CFG 引导系数",
            sampler_name: "采样器",
            scheduler: "调度器",
            startat_step: "起始步",
            end_at_step: "结束步",
            scale_by: "放大倍数",
            filename_prefix: "文件名前缀",
            positive_prompt: "正向提示词",
        };

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const r = onNodeCreated?.apply(this, arguments);

            this.widgets?.forEach((widget) => {
                if (widgetLabels[widget.name]) {
                    widget.label = widgetLabels[widget.name];
                }
            });

            // 输出端口中文名（Python 端已设置，此处为保险）
            if (this.outputs) {
                const outputLabels = ["图像", "保存路径", "生成配置"];
                this.outputs.forEach((output, i) => {
                    if (outputLabels[i]) output.label = outputLabels[i];
                });
            }

            return r;
        };
    },
});
/**
 * 南光AIGC-南光图像生成 前端扩展
 * 功能：随机种子按钮、提示词高度优化、自动清理旧工作流残留端口
 */
import { app } from "../../../scripts/app.js";

const NODE_NAME = "NK_AIGC_NanGuangImageGeneration";
const MAX_SEED = 0xffffffffffffffff;

app.registerExtension({
    name: "NK_AIGC.NanGuangImageGeneration",

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_NAME) return;

        // 核心清理逻辑：删除所有名为 image 或 image_* 的输入端口
        const removeExtraInputs = (node) => {
            if (!node.inputs) return;
            let removed = false;
            for (let i = node.inputs.length - 1; i >= 0; i--) {
                const name = node.inputs[i].name;
                if (name === "image" || name.startsWith("image_")) {
                    node.removeInput(i);
                    removed = true;
                }
            }
            if (removed) {
                node.setDirtyCanvas(true, true);
            }
        };

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            onNodeCreated?.apply(this, arguments);
            
            removeExtraInputs(this); // 新建节点时清理

            let seedWidget = null;
            for (const w of this.widgets || []) {
                if (w.name === "seed") { seedWidget = w; break; }
            }

            this.addWidget("button", "🎲 随机种子", null, () => {
                if (seedWidget) {
                    seedWidget.value = Math.floor(Math.random() * MAX_SEED);
                    this.graph?.setDirtyCanvas(true, true);
                }
            });

            for (const w of this.widgets || []) {
                if (w.type === "multiline" || w.options?.multiline) {
                    w.options = w.options || {};
                    w.height = Math.max(w.height || 80, 90);
                }
            }

            const w = Math.max(this.size[0], 340);
            const h = Math.max(this.size[1], 520);
            this.setSize([w, h]);
        };

        // 加载旧工作流时强制清理残留的端口
        const onConfigure = nodeType.prototype.onConfigure;
        nodeType.prototype.onConfigure = function (info) {
            const r = onConfigure?.apply(this, arguments);
            // 延迟一点执行，确保基础端口加载完毕
            setTimeout(() => removeExtraInputs(this), 20);
            return r;
        };
    },
});
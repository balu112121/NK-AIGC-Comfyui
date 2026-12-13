import { app } from "../../scripts/app.js";

app.registerExtension({
    name: "NK.AIGC.ImageScale",
    async beforeRegisterNodeDef(nodeType, nodeData, app) {
        if (nodeData.name === "NK_AIGC_ImageScale") {
            const onNodeCreated = nodeType.prototype.onNodeCreated;
            nodeType.prototype.onNodeCreated = function () {
                if (onNodeCreated) {
                    onNodeCreated.apply(this, arguments);
                }

                // 添加底部提示文本（通过添加一个不可交互的只读 widget 模拟参考图效果）
                const tipWidget = this.addWidget(
                    "text", 
                    "", 
                    "使用提示   等比缩放 | 独立开关控制", 
                    () => {}, 
                    {
                        serialize: false,
                        disabled: true, // 禁用交互
                    }
                );

                // 稍微调整节点宽度以更好显示
                const minWidth = 280;
                if (this.size[0] < minWidth) {
                    this.setSize([minWidth, this.size[1]]);
                }
            };
        }
    }
});
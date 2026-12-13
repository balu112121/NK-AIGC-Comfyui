import { app } from "../../scripts/app.js";

// 核心逻辑：动态维护图像输入口的数量
function updateDynamicInputs(node) {
    // 获取当前属于图像系列的输入口 (匹配 "图像" 或以 "图像" 开头带数字的名字)
    let imageInputs = node.inputs.filter(inp => inp.name === "图像" || /^图像\d+$/.test(inp.name));
    
    // 如果连基础口都没了，直接退出
    if (imageInputs.length === 0) return;

    // 找出最后一个有连线的索引位置
    let lastConnectedIndex = -1;
    for (let i = 0; i < imageInputs.length; i++) {
        if (imageInputs[i].link != null) {
            lastConnectedIndex = i;
        }
    }

    // 计算目标需要的端口数量：
    // 如果有连线，目标数量 = 最后一个连线的索引 + 2 (即多留一个空位供下次连线)
    // 如果没有任何连线，目标数量 = 1 (只保留第一个基础口)
    // 最多不超过 10 个端口
    let targetCount = Math.min(10, lastConnectedIndex + 2);
    if (targetCount < 1) targetCount = 1;

    // 增补端口 (如果当前数量少于目标)
    while (imageInputs.length < targetCount) {
        let nextIndex = imageInputs.length;
        let nextName = nextIndex === 0 ? "图像" : `图像${nextIndex}`;
        node.addInput(nextName, "IMAGE");
        
        // 重新获取一次列表，因为 addInput 改变了 node.inputs
        imageInputs = node.inputs.filter(inp => inp.name === "图像" || /^图像\d+$/.test(inp.name));
    }

    // 删减端口 (如果当前数量多于目标)
    while (imageInputs.length > targetCount) {
        let lastInput = imageInputs[imageInputs.length - 1];
        // 正常情况下准备删的肯定是没连线的空位
        if (lastInput.link != null) break; 
        
        let globalIndex = node.inputs.indexOf(lastInput);
        if (globalIndex !== -1) {
            node.removeInput(globalIndex);
        }
        imageInputs = node.inputs.filter(inp => inp.name === "图像" || /^图像\d+$/.test(inp.name));
    }

    // 自适应节点高度
    let newSize = node.computeSize();
    node.setSize([node.size[0], newSize[1]]);
    app.graph.setDirtyCanvas(true, true);
}

app.registerExtension({
    name: "NK.AIGC.GPTImage",
    async beforeRegisterNodeDef(nodeType, nodeData, app) {
        if (nodeData.name === "NK_AIGC_GPT_Image") {
            
            // 1. 节点创建时：初始化，只保留 1 个图像口
            const onNodeCreated = nodeType.prototype.onNodeCreated;
            nodeType.prototype.onNodeCreated = function () {
                const r = onNodeCreated?.apply(this, arguments);

                let imageInputs = this.inputs.filter(inp => inp.name === "图像" || /^图像\d+$/.test(inp.name));
                for (let i = imageInputs.length - 1; i >= 1; i--) {
                    let globalIndex = this.inputs.indexOf(imageInputs[i]);
                    if (globalIndex !== -1) this.removeInput(globalIndex);
                }
                
                this.setSize([this.size[0], this.computeSize()[1]]);

                // UI 美化
                try {
                    if (this.widgets) {
                        for (const w of this.widgets) {
                            if (w.name === "API密钥" && w.inputEl) {
                                w.inputEl.type = "password";
                                w.inputEl.placeholder = "输入 OpenAI API Key…";
                            }
                            if (w.name === "文本提示词" && w.inputEl) {
                                w.inputEl.rows = 5;
                            }
                        }
                    }
                } catch (e) {
                    console.warn("NK-AIGC GPT节点 UI 增强失败", e);
                }

                return r;
            };

            // 2. 监听连线变化，实现级联增加/收起
            const onConnectionsChange = nodeType.prototype.onConnectionsChange;
            nodeType.prototype.onConnectionsChange = function (type, index, connected, link_info, input) {
                const r = onConnectionsChange?.apply(this, arguments);
                if (type === LiteGraph.INPUT) {
                    // 延迟 10ms 保证节点自身内部结构处理完毕
                    setTimeout(() => updateDynamicInputs(this), 10);
                }
                return r;
            };

            // 3. 加载工作流时恢复状态
            const onConfigure = nodeType.prototype.onConfigure;
            nodeType.prototype.onConfigure = function(info) {
                const r = onConfigure?.apply(this, arguments);
                // 加载工作流时，等待连线恢复完毕再计算正确的端口数量
                setTimeout(() => updateDynamicInputs(this), 100);
                return r;
            };
        }
    },
});
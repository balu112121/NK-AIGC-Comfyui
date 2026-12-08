// NK-AIGC-Comfyui/web/js/glm_image_ext.js
import { app } from "../../scripts/app.js";

const NODE_TYPE = "NKGLMImage";
const MAX_IMAGES = 10;

app.registerExtension({
    name: "NK.AIGC.GLMImage.DynamicInputs",
    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_TYPE) return;

        // 1. 从节点定义中移除 图像1 ~ 图像10，使其在初始时不显示
        for (let i = 1; i <= MAX_IMAGES; i++) {
            if (nodeData.input?.optional) {
                delete nodeData.input.optional[`图像${i}`];
            }
        }

        // 2. 监听节点创建和连线变化
        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            onNodeCreated?.apply(this, arguments);
            const node = this;

            const onConnectionsChange = node.onConnectionsChange;
            node.onConnectionsChange = function (type, index, connected, link_info) {
                onConnectionsChange?.apply(this, arguments);
                if (type !== LiteGraph.INPUT) return;
                
                // 延迟执行同步，确保底层连线状态已更新
                setTimeout(() => syncDynamicInputs(node), 10);
            };
        };

        // 3. 加载工作流时恢复动态输入并同步状态
        const onConfigure = nodeType.prototype.onConfigure;
        nodeType.prototype.onConfigure = function (info) {
            // 如果保存了图像N的连线，先主动添加这些输入，防止连线丢失
            if (info && info.inputs) {
                for (const savedInput of info.inputs) {
                    const m = savedInput.name?.match(/^图像(\d+)$/);
                    if (m && savedInput.link) {
                        if (!this.inputs.some(i => i.name === savedInput.name)) {
                            this.addInput(savedInput.name, "IMAGE");
                        }
                    }
                }
            }
            
            onConfigure?.apply(this, arguments);
            
            setTimeout(() => syncDynamicInputs(this), 50);
        };
    },
});

function syncDynamicInputs(node) {
    if (!node.inputs) return;

    let maxConnected = 0;
    for (const inp of node.inputs) {
        const m = inp.name?.match(/^图像(\d+)$/);
        if (m && inp.link) {
            const n = parseInt(m[1], 10);
            if (!Number.isNaN(n)) maxConnected = Math.max(maxConnected, n);
        }
    }

    const mainImgConnected = node.inputs.find(i => i.name === "图像")?.link !== null;

    // 从后往前移除不需要的未连接槽位
    for (let i = node.inputs.length - 1; i >= 0; i--) {
        const inp = node.inputs[i];
        const m = inp.name?.match(/^图像(\d+)$/);
        if (m && !inp.link) {
            const n = parseInt(m[1], 10);
            if (!mainImgConnected) {
                // 主图像没连，移除所有未连接的图像N
                node.removeInput(i);
            } else if (n > maxConnected + 1) {
                // 主图像连了，移除超过 最大连接序号+1 的未连接槽位
                node.removeInput(i);
            }
        }
    }

    // 添加应该存在的槽位
    if (mainImgConnected) {
        if (maxConnected === 0) {
            // 如果主图像有连接但还没有子图像连接，显示图像1
            ensureSlot(node, 1);
        } else if (maxConnected < MAX_IMAGES) {
            // 如果子图像有连接，显示下一个空槽
            ensureSlot(node, maxConnected + 1);
        }
    }
    
    // 更新节点高度以适应输入增加/减少
    const newSize = node.computeSize();
    if (node.size[1] !== newSize[1]) {
        node.setSize([node.size[0], newSize[1]]);
    }
}

function ensureSlot(node, num) {
    const slotName = `图像${num}`;
    if (!node.inputs?.some((i) => i.name === slotName)) {
        node.addInput(slotName, "IMAGE");
    }
}
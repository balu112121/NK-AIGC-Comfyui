// web/js/nk_doubao_video_gen.js
import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const IMAGE_NAMES = ["图像", "图像1", "图像2", "图像3", "图像4",
                     "图像5", "图像6", "图像7", "图像8", "图像9"];
const MAX_IMAGES = IMAGE_NAMES.length;

/**
 * 动态折叠/展开图像输入槽。
 * 规则：可见槽数 = max(1, 最高已连接索引 + 2)，最多 10 个。
 *  - 初始：只显示「图像」
 *  - 连上「图像」：显示「图像」「图像1」
 *  - 连上「图像1」：显示「图像」「图像1」「图像2」
 *  - 断开末尾连接：多余的槽位自动收回
 * 只从末尾增删槽位，保证已连接线的 target_slot 索引不会错位。
 */
function rebuildImageSlots(node) {
    // 1. 首次调用时缓存全部 10 个图像槽对象
    if (!node._nkImageCache) {
        node._nkImageCache = {};
        for (const inp of node.inputs) {
            if (IMAGE_NAMES.includes(inp.name)) {
                node._nkImageCache[inp.name] = inp;
            }
        }
    }
    const cache = node._nkImageCache;
    if (Object.keys(cache).length === 0) return;

    // 2. 计算最高已连接的图像槽索引
    let highestConnected = -1;
    for (let i = 0; i < MAX_IMAGES; i++) {
        const inp = cache[IMAGE_NAMES[i]];
        if (inp && inp.link != null) highestConnected = i;
    }
    // 可见槽数 = 最高连接索引 + 1 个空槽；最少 1 个，最多 MAX_IMAGES
    const desiredCount = Math.min(MAX_IMAGES, Math.max(1, highestConnected + 2));

    // 3. 当前图像槽数量及位置
    const oldInputs = node.inputs.slice();
    const imgIndices = [];
    for (let i = 0; i < oldInputs.length; i++) {
        if (IMAGE_NAMES.includes(oldInputs[i].name)) imgIndices.push(i);
    }
    if (imgIndices.length === 0) return;
    if (imgIndices.length === desiredCount) return;

    const firstImgIdx = imgIndices[0];

    // 4. 构建新的图像槽列表（按名称顺序取前 desiredCount 个）
    const newImageInputs = [];
    for (let i = 0; i < desiredCount; i++) {
        newImageInputs.push(cache[IMAGE_NAMES[i]]);
    }

    // 5. 把图像槽按原位置插入非图像输入之间
    const nonImageInputs = oldInputs.filter(i => !IMAGE_NAMES.includes(i.name));
    let nonImgBeforeCount = 0;
    for (let i = 0; i < firstImgIdx; i++) {
        if (!IMAGE_NAMES.includes(oldInputs[i].name)) nonImgBeforeCount++;
    }
    const finalInputs = [
        ...nonImageInputs.slice(0, nonImgBeforeCount),
        ...newImageInputs,
        ...nonImageInputs.slice(nonImgBeforeCount),
    ];

    node.inputs = finalInputs;

    // 6. 更新所有指向本节点的 link 的 target_slot（按对象身份重新映射）
    const graph = node.graph;
    if (graph && graph.links) {
        const links = graph.links;
        const iter = Array.isArray(links)
            ? links.map((l, idx) => ({ id: idx, link: l }))
            : Object.keys(links).map(k => ({ id: k, link: links[k] }));
        for (const { link } of iter) {
            if (!link || link.target_id !== node.id) continue;
            const oldObj = oldInputs[link.target_slot];
            if (!oldObj) continue;
            const newSlot = finalInputs.indexOf(oldObj);
            if (newSlot >= 0) link.target_slot = newSlot;
        }
    }

    // 7. 重新对齐节点尺寸
    node.setSize(node.computeSize());
}

app.registerExtension({
    name: "NK.AIGC.DoubaoVideoGen",
    async beforeRegisterNodeDef(nodeType, nodeData, app) {
        if (nodeData.name !== "NK_AIGC_DoubaoVideoGen") return;

        // ── onNodeCreated：新节点初始收起，仅显示「图像」 ──
        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const r = onNodeCreated ? onNodeCreated.apply(this, arguments) : undefined;
            this._nkConfigured = false;

            // 延迟重建，避免与 ComfyUI 加载工作流的同步连接恢复竞争
            setTimeout(() => {
                if (!this._nkConfigured) rebuildImageSlots(this);
            }, 10);

            // 测试 API Key 按钮（复用 __init__.py 中的 /nk_aigc/doubao/test_key）
            this.addWidget("button", "🔌 测试 API Key", null, async () => {
                const apiKeyWidget = this.widgets.find(w => w.name === "API_Key");
                if (!apiKeyWidget || !apiKeyWidget.value.trim()) {
                    alert("请先填写 API Key");
                    return;
                }
                try {
                    const resp = await api.fetchApi("/nk_aigc/doubao/test_key", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ api_key: apiKeyWidget.value.trim() }),
                    });
                    const data = await resp.json();
                    if (data.ok) {
                        alert("API Key 有效，可访问火山方舟（本次测试走文本接口，不消耗视频额度）。");
                    } else {
                        alert("测试失败：" + (data.error || "未知错误"));
                    }
                } catch (e) {
                    alert("请求异常：" + e);
                }
            });

            return r;
        };

        // ── onConfigure：工作流加载后按实际连接状态重建 ──
        const onConfigure = nodeType.prototype.onConfigure;
        nodeType.prototype.onConfigure = function () {
            const r = onConfigure ? onConfigure.apply(this, arguments) : undefined;
            this._nkConfigured = true;
            rebuildImageSlots(this);
            return r;
        };

        // ── onConnectionsChange：手动连/断线时调整槽位 ──
        const onConnectionsChange = nodeType.prototype.onConnectionsChange;
        nodeType.prototype.onConnectionsChange = function (type, index, connected, link_info) {
            const r = onConnectionsChange ? onConnectionsChange.apply(this, arguments) : undefined;
            if (type === LiteGraph.INPUT) rebuildImageSlots(this);
            return r;
        };
    },
});
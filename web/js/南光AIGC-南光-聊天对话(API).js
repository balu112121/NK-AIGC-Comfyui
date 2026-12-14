// NK-AIGC-Comfyui/web/js/南光AIGC-南光-聊天对话(API).js
import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE_TYPE = "NK_AIGC_ChatDialogueAPI";
const TEST_PATH = "/nk_aigc/chat/test_key";

/** 从任意节点上读取 api_key 的值（widget 或 widgets_values） */
function readApiKeyFromNode(node) {
    if (!node) return "";
    const widget = node.widgets?.find((w) => w.name === "api_key");
    if (widget && typeof widget.value === "string" && widget.value.trim()) {
        return widget.value.trim();
    }
    if (Array.isArray(node.widgets_values) && node.widgets_values.length) {
        const value = node.widgets_values[0];
        if (typeof value === "string" && value.trim()) return value.trim();
    }
    return "";
}

/** 读取本节点当前生效的 API Key：优先 widget，其次连线到上游的值 */
function getCurrentApiKey(node) {
    const widget = node.widgets?.find((w) => w.name === "api_key");
    if (widget && typeof widget.value === "string" && widget.value.trim()) {
        return widget.value.trim();
    }
    const input = node.inputs?.find((i) => i.name === "api_key");
    if (input && input.link != null) {
        const link = app.graph.links[input.link];
        if (link) {
            const upstream = app.graph.getNodeById(link.origin_id);
            return readApiKeyFromNode(upstream);
        }
    }
    return "";
}

/**
 * 队列前处理：若本节点的 api_key 连线指向一个 isVirtualNode 虚拟节点
 * （例如「南光AIGC-API密钥」），把该上游节点的密钥值烘焙成字符串常量，
 * 否则后端会引用一个不参与执行的节点而报错。
 */
function bakeVirtualApiKey(prompt) {
    for (const nodeData of Object.values(prompt)) {
        if (!nodeData || nodeData.class_type !== NODE_TYPE) continue;
        const inputs = nodeData.inputs || {};
        const ref = inputs.api_key;
        if (!Array.isArray(ref) || ref.length !== 2) continue;
        const upstream = app.graph.getNodeById(Number(ref[0]));
        if (upstream?.isVirtualNode) {
            inputs.api_key = readApiKeyFromNode(upstream) || "";
        }
    }
}

app.registerExtension({
    name: "NK.AIGC.ChatDialogueAPI",
    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_TYPE) return;

        // 全局只包装一次 graphToPrompt
        if (!app.__nkChatApiKeyPatched) {
            app.__nkChatApiKeyPatched = true;
            const originalGraphToPrompt = app.graphToPrompt.bind(app);
            app.graphToPrompt = async function (...args) {
                const result = await originalGraphToPrompt(...args);
                try {
                    if (result?.output) bakeVirtualApiKey(result.output);
                } catch (err) {
                    console.warn("[NK-AIGC] 处理 api_key 连线失败", err);
                }
                return result;
            };
        }

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const result = onNodeCreated?.apply(this, arguments);
            const node = this;

            // 将 api_key 设置为密码框
            const apiKeyWidget = node.widgets?.find((w) => w.name === "api_key");
            if (apiKeyWidget?.inputEl) {
                apiKeyWidget.inputEl.type = "password";
                apiKeyWidget.inputEl.autocomplete = "off";
                apiKeyWidget.inputEl.placeholder = "可填写，或连接「南光AIGC-API密钥」输出";
            }

            // 添加测试按钮
            const testBtn = node.addWidget("button", "🔌 测试 API Key", null, async () => {
                const modelWidget = node.widgets?.find((w) => w.name === "model");
                const model = modelWidget?.value || "";
                const keyValue = getCurrentApiKey(node);
                const original = testBtn.name;
                testBtn.name = "测试中…";
                try {
                    const resp = await api.fetchApi(TEST_PATH, {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ api_key: keyValue, model }),
                    });
                    const data = await resp.json();
                    alert(
                        data.ok
                            ? `✅ API Key 可用\n模型：${data.model || model}`
                            : `❌ 测试失败\n${data.error || "未知错误"}`
                    );
                } catch (err) {
                    alert(`❌ 请求异常\n${err.message || err}`);
                } finally {
                    testBtn.name = original;
                }
            });
            testBtn.serialize = false;

            return result;
        };
    },
});
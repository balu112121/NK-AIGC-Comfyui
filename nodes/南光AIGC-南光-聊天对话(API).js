// web/js/南光AIGC-南光-聊天对话(API).js
import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE_TYPE = "NK_AIGC_ChatDialogueAPI";
const TEST_PATH = "/nk_aigc/chat/test_key";

app.registerExtension({
    name: "NK.AIGC.ChatDialogueAPI",
    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_TYPE) return;

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const result = onNodeCreated?.apply(this, arguments);
            const node = this;

            // ── API Key 输入：密码框 + 中文标签 + 占位提示 ──
            const apiKeyWidget = node.widgets?.find((w) => w.name === "api_key");
            if (apiKeyWidget) {
                apiKeyWidget.label = "南光AIGC-API密钥";
                if (apiKeyWidget.inputEl) {
                    apiKeyWidget.inputEl.type = "password";
                    apiKeyWidget.inputEl.autocomplete = "off";
                    apiKeyWidget.inputEl.placeholder = "留空则读取环境变量 ARK_API_KEY";
                }
            }

            // ── 测试按钮（环境变量兜底在后端完成） ──
            const testBtn = node.addWidget("button", "🔌 测试 API Key", null, async () => {
                const modelWidget = node.widgets?.find((w) => w.name === "model");
                const keyValue = (apiKeyWidget?.value || "").trim();
                const model = modelWidget?.value || "";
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
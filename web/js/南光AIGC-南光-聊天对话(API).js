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

            const btn = this.addWidget("button", "🔌 测试 Key", null, async () => {
                const apiKeyWidget = this.widgets?.find((w) => w.name === "api_key");
                const modelWidget = this.widgets?.find((w) => w.name === "model");
                const apiKey = (apiKeyWidget?.value || "").trim();
                const model = modelWidget?.value || "";

                if (!apiKey) {
                    alert("请先填写 API Key。");
                    return;
                }

                btn.name = "测试中…";
                try {
                    const resp = await api.fetchApi(TEST_PATH, {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ api_key: apiKey, model }),
                    });
                    const data = await resp.json();
                    if (data.ok) {
                        alert(`✅ Key 可用\n模型：${data.model || model}`);
                    } else {
                        alert(`❌ 测试失败\n${data.error || "未知错误"}`);
                    }
                } catch (err) {
                    alert(`❌ 请求异常\n${err.message || err}`);
                } finally {
                    btn.name = "🔌 测试 Key";
                }
            });

            btn.serialize = false; // 不写入工作流
            return result;
        };
    },
});
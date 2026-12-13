// NK-AIGC-Comfyui/web/js/qwen_image_prompt_optimizer.js

import { app } from "../../../scripts/app.js";
import { api } from "../../../scripts/api.js";

app.registerExtension({
    name: "NK.AIGC.QwenImagePromptOptimizer",
    async beforeRegisterNodeDef(nodeType, nodeData, app) {
        if (nodeData.name !== "NKQwenImagePromptOptimizer") return;

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const result = onNodeCreated?.apply(this, arguments);

            // ── 依赖状态提示（非阻塞，仅在控制台输出） ──
            (async () => {
                try {
                    const resp = await api.fetchApi(
                        "/goohai/qwen_image_prompt_optimizer/llama_status"
                    );
                    const status = await resp.json();
                    if (status.needs_install) {
                        console.warn(
                            "[NK-AIGC] llama-cpp-python 依赖状态：",
                            status.reason
                        );
                    } else {
                        console.log(
                            "[NK-AIGC] llama-cpp-python 依赖可用，版本：",
                            status.installed_version
                        );
                    }
                } catch (e) {
                    // 忽略
                }
            })();

            return result;
        };
    },
});
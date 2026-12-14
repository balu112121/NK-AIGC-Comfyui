// NK-AIGC-Comfyui/web/js/api_config.js
import { app } from "../../scripts/app.js";

const PLATFORM_CONFIG = {
  "DeepSeek（深度求索）": {
    base_url: "https://api.deepseek.com",
    default_model: "deepseek-chat",
    models: ["deepseek-chat", "deepseek-reasoner"],
  },
  "Kimi（Moonshot）": {
    base_url: "https://api.moonshot.cn/v1",
    default_model: "moonshot-v1-8k",
    models: [
      "moonshot-v1-8k",
      "moonshot-v1-32k",
      "moonshot-v1-128k",
      "kimi-k2-0711-preview",
    ],
  },
  "火山引擎（豆包）": {
    base_url: "https://ark.cn-beijing.volces.com/api/v3",
    default_model: "doubao-seed-evolving",
    models: [
      "doubao-seed-evolving",
      "doubao-seed-2.1-pro",
      "doubao-seed-2.1-lite",
      "doubao-seed-2.0-mini",
    ],
  },
  "火山方舟（Ark）": {
    base_url: "https://ark.cn-beijing.volces.com/api/v3",
    default_model: "deepseek-v4.1-flash",
    models: [
      "Doubao-Seedream-5.5",
      "deepseek-v4.1-flash",
      "glm-5.3",
      "kimi-k2.7-code",
      "doubao-seed-2.1-pro",
    ],
  },
  "火山引擎・火山方舟": {
    base_url: "https://ark.cn-beijing.volces.com/api/v3",
    default_model: "doubao-seed-2-1-lite-260915",
    models: ["doubao-seed-2-1-lite-260915"],
  },
  "阿里云百炼（DashScope）": {
    base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    default_model: "qwen-plus",
    models: ["qwen-plus", "qwen-max", "qwen-turbo", "qwen3.7-plus"],
  },
};

app.registerExtension({
  name: "nk.aigc.apiConfig",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== "NK_AIGC_MultiPlatformApiConfig") return;

    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const r = onNodeCreated?.apply(this, arguments);

      const platformWidget = this.widgets.find((w) => w.name === "平台");
      const modelWidget = this.widgets.find((w) => w.name === "模型");
      const baseUrlWidget = this.widgets.find((w) => w.name === "自定义Base_URL");

      if (!platformWidget || !modelWidget) return r;

      const refreshModels = (platform) => {
        const cfg = PLATFORM_CONFIG[platform];
        if (!cfg) return;
        modelWidget.options.values = [...cfg.models];
        if (!cfg.models.includes(modelWidget.value)) {
          modelWidget.value = cfg.default_model;
        }
        // 同步自定义 Base URL 占位提示（不覆盖用户已填内容）
        if (baseUrlWidget && !baseUrlWidget.value) {
          baseUrlWidget.options.placeholder = `默认：${cfg.base_url}`;
        }
        this.setDirtyCanvas?.(true, true);
      };

      const origPlatformCallback = platformWidget.callback;
      platformWidget.callback = function (value) {
        origPlatformCallback?.apply(this, arguments);
        refreshModels(value);
      };

      // 初始化一次
      refreshModels(platformWidget.value);

      return r;
    };
  },
});
# NK-AIGC-Comfyui/nodes/api_config_node.py
from __future__ import annotations

import json
import urllib.request
import urllib.error


# ── 各平台配置 ──────────────────────────────────────────────
PLATFORM_CONFIG = {
    "DeepSeek（深度求索）": {
        "base_url": "https://api.deepseek.com",
        "default_model": "deepseek-chat",
        "models": [
            "deepseek-chat",
            "deepseek-reasoner",
        ],
        "note": "OpenAI 兼容接口，Base URL 无需带 /v1（SDK 会自动补全）。",
    },
    "Kimi（Moonshot）": {
        "base_url": "https://api.moonshot.cn/v1",
        "default_model": "moonshot-v1-8k",
        "models": [
            "moonshot-v1-8k",
            "moonshot-v1-32k",
            "moonshot-v1-128k",
            "kimi-k2-0711-preview",
        ],
        "note": "国内使用 moonshot.cn；海外可改为 api.moonshot.ai/v1。",
    },
    "火山引擎（豆包）": {
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "default_model": "doubao-seed-evolving",
        "models": [
            "doubao-seed-evolving",
            "doubao-seed-2.1-pro",
            "doubao-seed-2.1-lite",
            "doubao-seed-2.0-mini",
        ],
        "note": "火山方舟 OpenAI 兼容端点；区域不同 Base URL 可能变化。",
    },
    "火山方舟（Ark）": {
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "default_model": "deepseek-v4.1-flash",
        "models": [
            "Doubao-Seedream-5.5",
            "deepseek-v4.1-flash",
            "glm-5.3",
            "kimi-k2.7-code",
            "doubao-seed-2.1-pro",
        ],
        "note": "与火山引擎共用 Ark 网关；模型广场可任选文本模型，Doubao-Seedream-5.5 为图像生成模型。",
    },
    "火山引擎・火山方舟": {
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "default_model": "doubao-seed-2-1-lite-260915",
        "models": [
            "doubao-seed-2-1-lite-260915",
        ],
        "note": "火山引擎・火山方舟专用预设；模型采用 doubao-seed-2-1-lite-260915。",
    },
    "阿里云百炼（DashScope）": {
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
        "models": [
            "qwen-plus",
            "qwen-max",
            "qwen-turbo",
            "qwen3.7-plus",
        ],
        "note": "使用 OpenAI 兼容模式；如启用 Workspace 可替换为带 WorkspaceId 的地址。",
    },
}

PLATFORM_OPTIONS = list(PLATFORM_CONFIG.keys())


def _verify_connection(platform: str, api_key: str, base_url: str) -> str:
    """调用 /models 端点做轻量连通性验证。返回空字符串表示成功，否则返回错误信息。"""
    if not api_key:
        return "未填写 API 密钥"
    url = base_url.rstrip("/") + "/models"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "NK-AIGC-Comfyui/ApiConfig",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status == 200:
                return ""
            return f"HTTP {resp.status}"
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            pass
        return f"HTTP {e.code}：{body or e.reason}"
    except Exception as e:
        return f"网络异常：{e}"


class NK_AIGC_MultiPlatformApiConfig:
    """
    南光AIGC-多平台API配置（子节点）
    输出 api_key / base_url / platform / model / verify_message，
    供下游节点（如提示词优化、图像反推等）直接消费。
    """

    CATEGORY = "南光AIGC/API"
    FUNCTION = "configure"
    RETURN_TYPES = ("STRING", "STRING", "STRING", "STRING", "STRING")
    RETURN_NAMES = ("API密钥", "Base URL", "平台", "模型", "验证信息")
    OUTPUT_NODE = False
    DESCRIPTION = "多平台 API 配置子节点：选择平台后自动匹配 Base URL 与可用模型列表，并可选做连通性验证。"

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "平台": (PLATFORM_OPTIONS, {"default": PLATFORM_OPTIONS[0]}),
                "API密钥": ("STRING", {
                    "default": "",
                    "multiline": False,
                    "placeholder": "粘贴对应平台的 API Key",
                }),
                "模型": (PLATFORM_CONFIG[PLATFORM_OPTIONS[0]]["models"], {
                    "default": PLATFORM_CONFIG[PLATFORM_OPTIONS[0]]["default_model"],
                }),
                "验证连通性": ("BOOLEAN", {"default": False}),
            },
            "optional": {
                "自定义Base_URL": ("STRING", {
                    "default": "",
                    "multiline": False,
                    "placeholder": "留空则使用平台默认地址；如需代理/私有网关可在此覆盖",
                }),
            },
        }

    def configure(self, 平台, API密钥, 模型, 验证连通性, 自定义Base_URL=""):
        cfg = PLATFORM_CONFIG[平台]
        base_url = (自定义Base_URL or "").strip() or cfg["base_url"]

        verify_msg = ""
        if 验证连通性:
            verify_msg = _verify_connection(平台, API密钥.strip(), base_url)
            if verify_msg:
                verify_msg = f"[{平台}] 连通性验证失败：{verify_msg}"
            else:
                verify_msg = f"[{平台}] 连通性验证成功（/models 可达）"
        else:
            verify_msg = f"[{平台}] 未执行连通性验证"

        return (API密钥.strip(), base_url, 平台, 模型, verify_msg)


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_MultiPlatformApiConfig": NK_AIGC_MultiPlatformApiConfig,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_MultiPlatformApiConfig": "南光AIGC-多平台API配置",
}
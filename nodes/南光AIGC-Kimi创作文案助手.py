# NK-AIGC-Comfyui/nodes/kimi_copywriter_node.py

import base64
import io
from typing import Any

import numpy as np
import torch
from PIL import Image

try:
    from openai import OpenAI
except ImportError:
    OpenAI = None

CATEGORY = "南光AIGC/文案"

MODEL_ID_MAP = {
    "K3.1 Pro": "kimi-k3.1-pro",
    "K2.8 Preview": "kimi-for-coding",
}

BASE_URL = "https://api.moonshot.cn/v1"


def _tensor_to_data_uri(image_tensor: torch.Tensor) -> str:
    """将 ComfyUI 的 IMAGE 张量 (B,H,W,C) 转为 base64 data URI。"""
    tensor = image_tensor[0] if image_tensor.dim() == 4 else image_tensor
    array = (tensor.cpu().numpy() * 255.0).clip(0, 255).astype(np.uint8)
    pil_image = Image.fromarray(array, mode="RGB")
    buffer = io.BytesIO()
    pil_image.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("utf-8")
    return f"data:image/png;base64,{encoded}"


class NKAIGCKimiCopywriter:
    """南光AIGC-Kimi创作文案助手"""

    @classmethod
    def INPUT_TYPES(cls):
        # 图像1～图像10：默认隐藏，由前端根据连接情况动态显示
        optional_images = {
            f"图像{i}": ("IMAGE", {"tooltip": f"第 {i} 张参考图像（可选，连接上一张后显示）"})
            for i in range(1, 11)
        }
        return {
            "required": {
                # 主图像插槽：级联展开的起点
                "图像": (
                    "IMAGE",
                    {"tooltip": "主图像输入。连接后将依次展开「图像1」～「图像10」可选插槽。"},
                ),
                "用户提示词": (
                    "STRING",
                    {
                        "multiline": True,
                        "default": "",
                        "placeholder": "描述你希望 Kimi 创作的文案内容、风格或要求…",
                    },
                ),
                "API密钥": (
                    "STRING",
                    {
                        "default": "",
                        "multiline": False,
                        "tooltip": "在 Kimi 开放平台申请：https://platform.moonshot.cn/",
                    },
                ),
                "模型": (list(MODEL_ID_MAP.keys()), {"default": "K3.1 Pro"}),
                "系统提示词": (
                    "STRING",
                    {
                        "multiline": True,
                        "default": "你是一位专业的中文文案创作者，擅长根据用户要求和参考图片写出自然、有感染力的文案。",
                    },
                ),
            },
            "optional": optional_images,
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("文本",)
    FUNCTION = "generate"
    CATEGORY = CATEGORY

    def generate(
        self,
        图像: torch.Tensor,
        用户提示词: str,
        API密钥: str,
        模型: str,
        系统提示词: str,
        **kwargs: Any,
    ):
        if OpenAI is None:
            return ("❌ 缺少 openai 依赖，请执行：pip install openai",)

        api_key = (API密钥 or "").strip()
        if not api_key:
            return ("❌ 请在「API密钥」中填入 Kimi API Key。",)

        prompt = (用户提示词 or "").strip()
        if not prompt:
            return ("❌ 请填写「用户提示词」。",)

        image_parts: list[dict] = []

        # ── 主图像「图像」 ──
        if 图像 is not None:
            try:
                data_uri = _tensor_to_data_uri(图像)
                image_parts.append(
                    {"type": "image_url", "image_url": {"url": data_uri}}
                )
            except Exception as exc:
                return (f"❌ 主图像编码失败：{exc}",)

        # ── 动态扩展插槽「图像1」～「图像10」 ──
        for i in range(1, 11):
            tensor = kwargs.get(f"图像{i}")
            if tensor is not None:
                try:
                    data_uri = _tensor_to_data_uri(tensor)
                    image_parts.append(
                        {"type": "image_url", "image_url": {"url": data_uri}}
                    )
                except Exception as exc:
                    return (f"❌ 图像{i} 编码失败：{exc}",)

        content: list[dict] = [*image_parts]
        content.append({"type": "text", "text": prompt})

        messages = [
            {
                "role": "system",
                "content": 系统提示词 or "你是一位专业的中文文案创作者。",
            },
            {"role": "user", "content": content},
        ]

        model_id = MODEL_ID_MAP.get(模型, "kimi-k3.1-pro")

        try:
            client = OpenAI(api_key=api_key, base_url=BASE_URL)
            completion = client.chat.completions.create(
                model=model_id,
                messages=messages,
                timeout=120,
            )
            text = (completion.choices[0].message.content or "").strip()
            return (text,)
        except Exception as exc:
            return (f"❌ Kimi API 调用失败：{exc}",)


NODE_CLASS_MAPPINGS = {"NKAIGCKimiCopywriter": NKAIGCKimiCopywriter}
NODE_DISPLAY_NAME_MAPPINGS = {
    "NKAIGCKimiCopywriter": "南光AIGC-Kimi创作文案助手"
}
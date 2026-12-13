# NK-AIGC-Comfyui/nodes/南光AIGC-Z-Image-Turbo图像.py
"""
南光AIGC-Z-Image-Turbo图像
通过阿里云百炼 DashScope 原生同步接口调用 z-image-turbo。
接口：POST /api/v1/services/aigc/multimodal-generation/generation
"""

import io
import json
import requests
import torch
import numpy as np
from PIL import Image

CATEGORY = "南光AIGC/Z-Image"

# 官方原生同步端点（旧域名仍可用，不要用 compatible-mode）
API_URL = (
    "https://dashscope.aliyuncs.com/api/v1/services/aigc/"
    "multimodal-generation/generation"
)


class NK_AIGC_ZImageTurbo:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "prompt": ("STRING", {"multiline": True, "default": "", "display_name": "提示词"}),
                "api_key": ("STRING", {"default": "", "display_name": "API密钥"}),
                "aspect_ratio": (
                    ["1:1", "2:3", "3:2", "3:4", "4:3", "7:9", "9:7", "9:16", "9:21", "16:9", "21:9"],
                    {"default": "1:1", "display_name": "比例"},
                ),
                "num_images": ("INT", {"default": 1, "min": 1, "max": 4, "step": 1, "display_name": "张数"}),
            }
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("图像",)
    FUNCTION = "generate"
    CATEGORY = CATEGORY

    RATIO_TO_SIZE = {
        "1:1": "1280*1280",
        "2:3": "1024*1536",
        "3:2": "1536*1024",
        "3:4": "1104*1472",
        "4:3": "1472*1104",
        "7:9": "1120*1440",
        "9:7": "1440*1120",
        "9:16": "864*1536",
        "9:21": "720*1680",
        "16:9": "1536*864",
        "21:9": "1680*720",
    }

    def generate(self, prompt: str, api_key: str, aspect_ratio: str, num_images: int):
        if not prompt or not prompt.strip():
            raise ValueError("提示词不能为空。")

        key = (api_key or "").strip()
        if not key:
            raise ValueError("API密钥不能为空。")
        if not key.startswith("sk-") or any(c.isspace() for c in key):
            raise ValueError(
                "API密钥格式异常。百炼 DashScope Key 应为「sk-」开头的连续字符串，不含空格。\n"
                "请到百炼控制台 → API-KEY管理 重新创建并复制。"
            )

        prompt_text = prompt.strip()[:800]
        if len(prompt.strip()) > 800:
            print(f"[NK-AIGC] 提示词超过 800 字符，已截断。")

        size = self.RATIO_TO_SIZE.get(aspect_ratio, "1280*1280")
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }

        tensors = []
        for idx in range(num_images):
            payload = {
                "model": "z-image-turbo",
                "input": {
                    "messages": [
                        {"role": "user", "content": [{"text": prompt_text}]}
                    ]
                },
                "parameters": {
                    "size": size,
                    "prompt_extend": False,   # false 价格是 true 的一半
                    "watermark": False,
                },
            }

            try:
                resp = requests.post(API_URL, headers=headers, json=payload, timeout=180)
            except requests.exceptions.RequestException as e:
                raise RuntimeError(f"网络请求失败：{e}") from e

            if resp.status_code != 200:
                detail = self._parse_error(resp)
                raise RuntimeError(
                    f"百炼 API 返回 HTTP {resp.status_code}：{detail}\n\n"
                    "针对错误码的排查方向：\n"
                    "  Arrearage → 账户欠费，请到费用中心充值；\n"
                    "  InvalidApiKey → 密钥无效，重新创建 sk- 密钥；\n"
                    "  InvalidParameter → 检查 size 是否在 512×512 ~ 2048×2048 范围内；\n"
                    "  ModelNotFound → 到模型广场开通 z-image-turbo。"
                )

            data = resp.json()
            image_url = self._extract_image_url(data)
            if not image_url:
                snippet = json.dumps(data, ensure_ascii=False)[:600]
                raise RuntimeError(f"响应中未找到图像 URL。内容：{snippet}")

            try:
                img_resp = requests.get(image_url, timeout=120)
                img_resp.raise_for_status()
                pil_img = Image.open(io.BytesIO(img_resp.content)).convert("RGB")
            except Exception as e:
                raise RuntimeError(f"下载第 {idx + 1} 张图像失败：{e}") from e

            arr = np.array(pil_img).astype("float32") / 255.0
            tensors.append(torch.from_numpy(arr).unsqueeze(0))

        return (torch.cat(tensors, dim=0),)

    @staticmethod
    def _extract_image_url(data: dict):
        try:
            choices = data.get("output", {}).get("choices", [])
            for choice in choices:
                for item in choice.get("message", {}).get("content", []):
                    if isinstance(item, dict) and "image" in item:
                        return item["image"]
        except Exception:
            pass
        return None

    @staticmethod
    def _parse_error(resp) -> str:
        try:
            body = resp.json()
            return f"[{body.get('code', '')}] {body.get('message', '')}".strip(" []")
        except Exception:
            return (resp.text or "").strip()[:500] or "（无响应体）"


NODE_CLASS_MAPPINGS = {"NK_AIGC_ZImageTurbo": NK_AIGC_ZImageTurbo}
NODE_DISPLAY_NAME_MAPPINGS = {"NK_AIGC_ZImageTurbo": "南光AIGC-Z-Image-Turbo图像"}
# nodes/qwen_image_node.py
import base64
import io
import json
import urllib.request
import urllib.error

import numpy as np
import torch
from PIL import Image


class NKQwenImageNode:
    CATEGORY = "南光AIGC/千问"
    FUNCTION = "generate"
    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("图像",)

    # ✅ 使用 DashScope 原生端点（通用，无需 WorkspaceId）
    _API_URL = "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"

    @classmethod
    def INPUT_TYPES(cls):
        image_inputs = {}
        for i in range(1, 11):
            image_inputs[f"image_{i}"] = ("IMAGE",)

        return {
            "required": {
                "prompt": ("STRING", {"default": "", "multiline": True}),
                "api_key": ("STRING", {"default": ""}),
                "ratio": (
                    ["1:1", "3:4", "4:3", "9:16", "16:9", "2:3", "3:2"],
                    {"default": "3:4"},
                ),
                "num_images": ("INT", {"default": 1, "min": 1, "max": 6, "step": 1}),
                "model": (
                    [
                        "qwen-image-3.0-pro",
                        "qwen-image-3.0",
                        "qwen-image-2.1-pro",
                        "qwen-image-2.1-turbo",
                    ],
                    {"default": "qwen-image-3.0"},
                ),
            },
            "optional": image_inputs,
        }

    @classmethod
    def _ratio_to_size(cls, ratio: str) -> str:
        # 原生端点尺寸格式使用 * 分隔
        mapping = {
            "1:1": "1024*1024", "3:4": "1024*1365", "4:3": "1365*1024",
            "9:16": "768*1365", "16:9": "1365*768",
            "2:3": "1024*1536", "3:2": "1536*1024",
        }
        return mapping.get(ratio, "1024*1365")

    @classmethod
    def _tensor_to_data_url(cls, tensor: torch.Tensor) -> str:
        image_np = (tensor[0].cpu().numpy() * 255.0).clip(0, 255).astype(np.uint8)
        pil_image = Image.fromarray(image_np, mode="RGB")
        buffer = io.BytesIO()
        pil_image.save(buffer, format="PNG")
        b64 = base64.b64encode(buffer.getvalue()).decode("utf-8")
        return f"data:image/png;base64,{b64}"

    def generate(self, prompt, api_key, ratio, num_images, model, **kwargs):
        if not api_key or not api_key.strip():
            raise ValueError("【南光AIGC-千问Qwen-Image图像】API 密钥不能为空。")
        if not prompt or not prompt.strip():
            raise ValueError("【南光AIGC-千问Qwen-Image图像】提示词不能为空。")

        # 收集参考图
        image_items = []
        for i in range(1, 11):
            tensor = kwargs.get(f"image_{i}")
            if tensor is not None:
                image_items.append({"image": self._tensor_to_data_url(tensor)})

        content = image_items + [{"text": prompt}]
        body = {
            "model": model,
            "input": {"messages": [{"role": "user", "content": content}]},
            "parameters": {
                "size": self._ratio_to_size(ratio),
                "n": num_images,
                "prompt_extend": True,
            },
        }

        request = urllib.request.Request(
            self._API_URL,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key.strip()}",
            },
            method="POST",
        )

        # 调试打印：确认实际请求的 URL
        print(f"[NK-AIGC-千问] 请求端点: {self._API_URL}")
        print(f"[NK-AIGC-千问] 请求模型: {model}，尺寸: {self._ratio_to_size(ratio)}")

        try:
            with urllib.request.urlopen(request, timeout=600) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            error_body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(
                f"DashScope API 返回错误（HTTP {e.code}）。\n"
                f"请求 URL：{self._API_URL}\n"
                f"错误详情：{error_body[:1500]}"
            )

        # 解析图像 URL
        try:
            urls = [
                item["image"]
                for choice in payload["output"]["choices"]
                for item in choice["message"]["content"]
                if "image" in item
            ]
        except (KeyError, IndexError, TypeError):
            raise RuntimeError(
                f"无法解析返回格式：{json.dumps(payload, ensure_ascii=False)[:800]}"
            )

        if not urls:
            raise RuntimeError("API 未返回任何图像。")

        # 下载并转换为 IMAGE tensor
        output_tensors = []
        for url in urls:
            img_req = urllib.request.Request(url, headers={"User-Agent": "NK-AIGC-Comfyui"})
            with urllib.request.urlopen(img_req, timeout=120) as resp:
                image_bytes = resp.read()
            pil_image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
            image_np = np.array(pil_image).astype(np.float32) / 255.0
            output_tensors.append(torch.from_numpy(image_np).unsqueeze(0))

        batch_tensor = output_tensors[0] if len(output_tensors) == 1 else torch.cat(output_tensors, dim=0)
        return (batch_tensor,)


NODE_CLASS_MAPPINGS = {
    "NKQwenImage": NKQwenImageNode,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NKQwenImage": "南光AIGC-千问Qwen-Image图像",
}
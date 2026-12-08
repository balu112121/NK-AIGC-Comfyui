# NK-AIGC-Comfyui/nodes/glm_image_node.py

import base64
import io
import json
import urllib.request
import urllib.error
from typing import Any

import numpy as np
import torch
from PIL import Image

# ── 智谱官方 API ──────────────────────────────────────────────
ZHIPU_CREATE_URL = "https://open.bigmodel.cn/api/paas/v4/images/generations"

# 智谱 GLM-Image 官方推荐尺寸（比例 → 尺寸）
RATIO_SIZE_MAP = {
    "1:1":  "1024x1024",
    "3:4":  "864x1152",
    "4:3":  "1152x864",
    "16:9": "1344x768",
    "9:16": "768x1344",
}

MAX_IMAGES = 10  # 折叠输入槽位数量


# ── 图像下载 / 解码 ──────────────────────────────────────────
def _bytes_to_tensor(raw: bytes) -> torch.Tensor:
    pil_img = Image.open(io.BytesIO(raw)).convert("RGB")
    np_img = np.array(pil_img).astype(np.float32) / 255.0
    return torch.from_numpy(np_img).unsqueeze(0)


def _url_or_data_to_tensor(value: str) -> torch.Tensor:
    """支持 http(s) URL 与 base64 data URL。"""
    if value.startswith("http://") or value.startswith("https://"):
        req = urllib.request.Request(value, headers={"User-Agent": "NK-AIGC-Comfyui"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read()
    else:
        # data:image/png;base64,xxxx 或纯 base64
        b64 = value.split(",", 1)[-1] if "," in value else value
        raw = base64.b64decode(b64)
    return _bytes_to_tensor(raw)


# ── 智谱官方图像生成 ──────────────────────────────────────────
def _call_zhipu_image_generation(
    api_key: str,
    prompt: str,
    size: str,
    n: int = 1,
    model: str = "glm-image",
    quality: str = "hd",
) -> list[str]:
    """调用智谱 /paas/v4/images/generations，返回图片 URL / data URL 列表。"""
    payload = {
        "model": model,
        "prompt": prompt,
        "size": size,
        "quality": quality,
        "n": n,
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        ZHIPU_CREATE_URL,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            result = json.load(resp)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"智谱 API 请求失败 (HTTP {exc.code})：{detail[-800:]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"网络请求智谱 API 失败：{exc.reason}") from exc

    data = result.get("data") or []
    items: list[str] = []
    for item in data:
        if item.get("url"):
            items.append(item["url"])
        elif item.get("b64_json"):
            items.append(f"data:image/png;base64,{item['b64_json']}")
    if not items:
        raise RuntimeError(
            f"智谱 API 未返回图片 URL：{json.dumps(result, ensure_ascii=False)[:800]}"
        )
    return items


# ── 节点类 ────────────────────────────────────────────────────
class NKGLMImage:
    """南光AIGC-GLM-Image图像：通过智谱官方 API 调用 GLM-Image 生成图像。"""

    @classmethod
    def INPUT_TYPES(cls):
        # 可选输入：主「图像」 + 折叠「图像1」~「图像10」
        optional: dict[str, Any] = {"图像": ("IMAGE",)}
        for i in range(1, MAX_IMAGES + 1):
            optional[f"图像{i}"] = ("IMAGE",)

        return {
            "required": {
                "提示词": ("STRING", {
                    "multiline": True,
                    "default": "",
                    "placeholder": "输入图像生成提示词…",
                }),
                "API密钥": ("STRING", {
                    "default": "",
                    "multiline": False,
                    "placeholder": "智谱 API Key（open.bigmodel.cn）",
                }),
                "比例": (list(RATIO_SIZE_MAP.keys()), {"default": "3:4"}),
                "张数": ("INT", {"default": 1, "min": 1, "max": 4, "step": 1}),
                "模型": ("STRING", {"default": "glm-image"}),
                "质量": (["hd", "standard"], {"default": "hd"}),
            },
            "optional": optional,
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("图像",)
    FUNCTION = "generate"
    CATEGORY = "南光AIGC/智谱"

    def generate(
        self,
        提示词: str,
        API密钥: str,
        比例: str,
        张数: int,
        模型: str,
        质量: str,
        **kwargs: Any,
    ):
        api_key = (API密钥 or "").strip()
        prompt = (提示词 or "").strip()
        if not api_key:
            raise ValueError("API密钥不能为空。请填写智谱开放平台（open.bigmodel.cn）的 API Key。")
        if not prompt:
            raise ValueError("提示词不能为空。")

        # 图像输入仅作界面兼容：智谱官方 GLM-Image 文生图端点当前不接受图像输入
        has_image_input = kwargs.get("图像") is not None or any(
            kwargs.get(f"图像{i}") is not None for i in range(1, MAX_IMAGES + 1)
        )
        if has_image_input:
            print(
                "[NK-AIGC-GLM-Image] 提示：智谱官方 GLM-Image 文生图 API 当前不接受图像输入，"
                "已忽略图像输入，仅使用提示词生成。"
            )

        size = RATIO_SIZE_MAP.get(比例, "864x1152")
        urls = _call_zhipu_image_generation(
            api_key=api_key,
            prompt=prompt,
            size=size,
            n=int(张数),
            model=模型 or "glm-image",
            quality=质量,
        )

        tensors = [_url_or_data_to_tensor(u) for u in urls]
        out = tensors[0] if len(tensors) == 1 else torch.cat(tensors, dim=0)
        return (out,)


NODE_CLASS_MAPPINGS = {"NKGLMImage": NKGLMImage}
NODE_DISPLAY_NAME_MAPPINGS = {"NKGLMImage": "南光AIGC-GLM-Image图像"}
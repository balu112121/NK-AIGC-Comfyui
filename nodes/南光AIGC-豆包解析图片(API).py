# nodes/南光AIGC-豆包解析图片.py
import io
import json
import base64
import urllib.request
import urllib.error

import torch
import numpy as np
from PIL import Image

CATEGORY = "南光AIGC/豆包"
ARK_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"

MODEL_PRESETS = [
    "doubao-seed-2-1-lite-260915",
    "doubao-seed-2-1-turbo-260628",
    "doubao-seed-2-1-pro-260915",
]

_MAX_IMAGE_BYTES = 10 * 1024 * 1024
_DEFAULT_MAX_TOKENS = 4096


def _tensor_to_base64_png(image_tensor: torch.Tensor) -> str:
    if image_tensor.ndim == 4:
        image_tensor = image_tensor[0]
    array = (image_tensor.cpu().numpy() * 255.0).clip(0, 255).astype(np.uint8)
    if array.shape[-1] == 4:
        pil_image = Image.fromarray(array, mode="RGBA")
    else:
        pil_image = Image.fromarray(array[..., :3], mode="RGB")

    buffer = io.BytesIO()
    pil_image.save(buffer, format="PNG", optimize=True)
    raw_bytes = buffer.getvalue()

    if len(raw_bytes) > _MAX_IMAGE_BYTES:
        buffer = io.BytesIO()
        pil_image.convert("RGB").save(buffer, format="JPEG", quality=88, optimize=True)
        raw_bytes = buffer.getvalue()
        if len(raw_bytes) > _MAX_IMAGE_BYTES:
            raise ValueError(f"图像体积超过 10MB 上限（当前 {len(raw_bytes)/1024/1024:.1f}MB）")
    b64 = base64.b64encode(raw_bytes).decode("utf-8")
    return f"data:image/png;base64,{b64}"


def _safe_json_loads(raw: str):
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]
        if text.endswith("```"):
            text = text[:-3]
    text = text.strip()
    if not text:
        return None
    return json.loads(text)


class NK_AIGC_DoubaoImageParser:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "图像": ("IMAGE",),
                # ⬇ 开启原生密码框模式 ⬇
                "API Key": ("STRING", {
                    "default": "", 
                    "multiline": False,
                    "password": True,
                }),
                "模型": (MODEL_PRESETS, {"default": MODEL_PRESETS[0]}),
                "系统提示词": ("STRING", {
                    "default": "你是一个专业的图像解析助手。请用中文回答，描述准确、简洁。",
                    "multiline": True,
                }),
                "用户提示词": ("STRING", {
                    "default": "请详细描述这张图片的内容，包括主体、场景、风格、光线和构图。",
                    "multiline": True,
                }),
                "输出 JSON": ("BOOLEAN", {"default": True, "label_on": "开启", "label_off": "关闭"}),
                "关闭深度思考": ("BOOLEAN", {"default": True, "label_on": "开启", "label_off": "关闭"}),
            },
            "optional": {
                "最大输出 Token": ("INT", {"default": _DEFAULT_MAX_TOKENS, "min": 256, "max": 16384, "step": 128}),
            },
        }

    RETURN_TYPES = ("STRING", "STRING")
    RETURN_NAMES = ("文本", "JSON")
    FUNCTION = "parse_image"
    CATEGORY = CATEGORY

    def parse_image(self, 图像, **kwargs):
        api_key = (kwargs.get("API Key") or "").strip()
        model = kwargs.get("模型") or MODEL_PRESETS[0]
        system_prompt = (kwargs.get("系统提示词") or "").strip()
        user_prompt = (kwargs.get("用户提示词") or "").strip()
        want_json = kwargs.get("输出 JSON", True)
        disable_thinking = kwargs.get("关闭深度思考", True)
        max_tokens = kwargs.get("最大输出 Token", _DEFAULT_MAX_TOKENS)

        if not api_key:
            raise ValueError("缺少 API Key。请在节点「API Key」框内填写。")

        try:
            data_uri = _tensor_to_base64_png(图像)
        except Exception as error:
            raise RuntimeError(f"图像编码失败：{error}") from error

        content_parts = [
            {"type": "image_url", "image_url": {"url": data_uri}},
            {"type": "text", "text": user_prompt or "请解析这张图片。"},
        ]

        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": content_parts})

        payload = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "stream": False,
        }

        if want_json:
            payload["response_format"] = {"type": "json_object"}
            if "json" not in user_prompt.lower():
                payload["messages"][-1]["content"][-1]["text"] += "\n\n请以 JSON 对象格式输出。"

        if disable_thinking:
            payload["thinking"] = {"type": "disabled"}

        request = urllib.request.Request(
            f"{ARK_BASE_URL}/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
            method="POST",
        )

        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                result = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            body = error.read().decode("utf-8", errors="replace")
            try:
                detail = json.loads(body)
                message = detail.get("error", {}).get("message") or body
            except Exception:
                message = body
            raise RuntimeError(f"火山方舟 API 返回 HTTP {error.code}：{message}") from error
        except urllib.error.URLError as error:
            raise RuntimeError(f"无法连接火山方舟 API：{error.reason}") from error

        choices = result.get("choices") or []
        if not choices:
            raise RuntimeError(f"API 未返回 choices：{json.dumps(result, ensure_ascii=False)[:800]}")

        message = choices[0].get("message") or {}
        raw_text = message.get("content") or ""
        文本 = raw_text.strip()

        if raw_text.strip():
            try:
                parsed = _safe_json_loads(raw_text)
                if isinstance(parsed, (dict, list)):
                    json_output = json.dumps(parsed, ensure_ascii=False, indent=2)
                else:
                    json_output = json.dumps({"raw": raw_text.strip()}, ensure_ascii=False, indent=2)
            except Exception:
                json_output = json.dumps({"raw": raw_text.strip()}, ensure_ascii=False, indent=2)
        else:
            json_output = json.dumps({"raw": ""}, ensure_ascii=False)

        return {"ui": {"text": [文本]}, "result": (文本, json_output)}

NODE_CLASS_MAPPINGS = {"NK_AIGC_DoubaoImageParser": NK_AIGC_DoubaoImageParser}
NODE_DISPLAY_NAME_MAPPINGS = {"NK_AIGC_DoubaoImageParser": "南光AIGC-豆包解析图片(API)"}
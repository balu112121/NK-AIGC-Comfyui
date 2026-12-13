import json
import base64
import io
import urllib.request
import urllib.error

import numpy as np
import torch
from PIL import Image
from comfy.utils import common_upscale


API_URL = "https://ark.cn-beijing.volces.com/api/v3/images/generations"

MODEL_OPTIONS = [
    "doubao-seedream-5-5-261028",
    "doubao-seedream-5-0-flash-260915",
    "doubao-seedream-5-0-260128",
    "doubao-seedream-5-0-pro-260628",
    "doubao-seedream-4-5-251128",
    "doubao-seedream-4-0-20260415",
]

ASPECT_RATIO_OPTIONS = [
    "1:1",
    "4:3",
    "3:4",
    "16:9",
    "9:16",
    "3:2",
    "2:3",
    "21:9",
]

# 将友好宽高比映射为 API 要求的 2K 像素尺寸
ASPECT_RATIO_TO_SIZE = {
    "1:1": "2048x2048",
    "4:3": "2368x1776",
    "3:4": "1776x2368",
    "16:9": "2816x1584",
    "9:16": "1584x2816",
    "3:2": "2496x1664",
    "2:3": "1664x2496",
    "21:9": "3136x1344",
}

BACKGROUND_OPTIONS = ["auto", "opaque", "transparent"]


def _tensor_to_base64(image_tensor: torch.Tensor) -> str:
    """ComfyUI IMAGE tensor -> PNG Base64 Data URL"""
    if image_tensor.dim() == 4:
        image_tensor = image_tensor[0]  # [B,H,W,C] -> [H,W,C]

    image_np = (image_tensor.cpu().numpy() * 255.0).clip(0, 255).astype(np.uint8)
    pil_image = Image.fromarray(image_np)
    buffer = io.BytesIO()
    pil_image.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("utf-8")
    return f"data:image/png;base64,{encoded}"


def _build_full_prompt(positive: str, negative: str) -> str:
    """将正向和负向提示词合成为一个发送给 API 的 prompt。"""
    positive = (positive or "").strip()
    negative = (negative or "").strip()
    if not negative:
        return positive
    if not positive:
        return f"不要出现以下内容：{negative}"
    return f"{positive}\n\n不要出现以下内容：{negative}"


class NK_AIGC_DoubaoImageGenAPI:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "正向提示词": (
                    "STRING",
                    {
                        "multiline": True,
                        "default": "",
                        "placeholder": "描述你想要生成的画面",
                    },
                ),
                "负向提示词": (
                    "STRING",
                    {
                        "multiline": True,
                        "default": "",
                        "placeholder": "描述你不希望出现的内容（会以自然语言附加到正向提示词中）",
                    },
                ),
                "API Key": (
                    "STRING",
                    {
                        "default": "",
                        "password": True,
                        "placeholder": "火山方舟 API Key",
                    },
                ),
                "模型": (MODEL_OPTIONS,),
                "宽高比": (ASPECT_RATIO_OPTIONS, {"default": "1:1"}),
                "背景": (BACKGROUND_OPTIONS, {"default": "auto"}),
                "图像数量": ("INT", {"default": 1, "min": 1, "max": 10, "step": 1}),
            },
            "optional": {
                # 最多 10 张图生图输入；JS 前端会把不需要的隐藏。
                **{f"图像{i}": ("IMAGE",) for i in range(1, 11)},
            },
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("图像",)
    FUNCTION = "generate"
    CATEGORY = "南光AIGC/豆包"

    def generate(self, 正向提示词, 负向提示词, **kwargs):
        api_key = (kwargs.get("API Key") or "").strip()
        model = kwargs.get("模型", MODEL_OPTIONS[0])
        
        aspect_ratio_input = kwargs.get("宽高比", "1:1")
        api_size = ASPECT_RATIO_TO_SIZE.get(aspect_ratio_input, "2048x2048")
        
        background = kwargs.get("背景", "auto")
        image_count = kwargs.get("图像数量", 1)

        if not api_key:
            raise ValueError("[南光AIGC-豆包图像生成] 请填写火山方舟 API Key。")

        prompt = _build_full_prompt(正向提示词, 负向提示词)
        if not prompt.strip():
            raise ValueError("[南光AIGC-豆包图像生成] 正向提示词不能为空。")

        # 收集所有有效输入图像（按槽序号 1→10）
        input_images = []
        for i in range(1, 11):
            img = kwargs.get(f"图像{i}")
            if img is None:
                continue
            input_images.append(img)

        payload = {
            "model": model,
            "prompt": prompt,
            "size": api_size,
            "background": background,
            "sequential_image_generation": "disabled",
        }

        if image_count > 1:
            payload["n"] = image_count

        # 图生图：加入参考图
        if input_images:
            payload["image"] = [_tensor_to_base64(img) for img in input_images]

        # 透明背景容错
        if background == "transparent" and not input_images:
            payload["background"] = "opaque"

        try:
            req = urllib.request.Request(
                API_URL,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {api_key}",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=120) as resp:
                result = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            if "InvalidEndpoint.ClosedEndpoint" in err_body:
                raise RuntimeError(
                    f"[南光AIGC-豆包图像生成] 推理接入点已关闭或不可用。\n"
                    f"排查建议：\n"
                    f"1. 登录火山方舟控制台，确认推理接入点状态为「运行中」。\n"
                    f"2. 检查该接入点是否已正确绑定当前模型。\n"
                    f"3. 在「开通管理」查看免费额度是否耗尽，或推理限额是否被触发。\n"
                    f"原始错误信息：{err_body}"
                )
            raise RuntimeError(
                f"[南光AIGC-豆包图像生成] API 请求失败 HTTP {e.code}: {err_body}"
            )
        except Exception as e:
            raise RuntimeError(f"[南光AIGC-豆包图像生成] 请求异常: {e}")

        # 解析返回图片
        images = []
        for item in result.get("data", []):
            b64 = item.get("b64_json")
            if not b64:
                url = item.get("url")
                if url:
                    with urllib.request.urlopen(url, timeout=60) as img_resp:
                        b64 = base64.b64encode(img_resp.read()).decode("utf-8")
            if not b64:
                continue
            pil = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
            arr = np.array(pil).astype(np.float32) / 255.0
            images.append(torch.from_numpy(arr))

        if not images:
            raise RuntimeError(
                "[南光AIGC-豆包图像生成] API 未返回可用图像，请检查提示词、模型权限或额度。"
            )

        # 多张输出时，统一尺寸后堆叠为批次
        if len(images) > 1:
            h, w = images[0].shape[0], images[0].shape[1]
            resized = []
            for img in images:
                if img.shape[0] != h or img.shape[1] != w:
                    img = common_upscale(
                        img.unsqueeze(0), w, h, "bilinear", "center"
                    ).squeeze(0)
                resized.append(img)
            batch = torch.stack(resized, dim=0)
        else:
            batch = images[0].unsqueeze(0)

        return (batch,)


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_DoubaoImageGenAPI": NK_AIGC_DoubaoImageGenAPI,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_DoubaoImageGenAPI": "南光AIGC-豆包图像生成(API)",
}
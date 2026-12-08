# nodes/gpt_image_node.py

import base64
import io
import torch
import numpy as np
from PIL import Image

try:
    from openai import OpenAI
except ImportError:
    OpenAI = None

# 模型映射
MODEL_MAP = {
    "GPT-Image2.0": "gpt-image-2",
    "GPT-Image2.5": "gpt-image-2.5-sunburst",
    "GPT-Image2.6": "gpt-image-2.5-sunburst",
}

# 尺寸映射
SIZE_MAP = {
    ("1024", "1:1"): "1024x1024",
    ("1024", "16:9"): "1536x1024",
    ("1024", "9:16"): "1024x1536",
    ("1024", "4:3"): "1536x1024",
    ("1024", "3:4"): "1024x1536",
    ("1024", "3:2"): "1536x1024",
    ("1024", "2:3"): "1024x1536",
    ("1024", "21:9"): "1536x1024",
    ("1536", "1:1"): "1024x1024",
    ("1536", "16:9"): "1536x1024",
    ("1536", "9:16"): "1024x1536",
    ("1536", "4:3"): "1536x1024",
    ("1536", "3:4"): "1024x1536",
    ("1536", "3:2"): "1536x1024",
    ("1536", "2:3"): "1024x1536",
    ("1536", "21:9"): "1536x1024",
}

def _tensor_to_pil(tensor: torch.Tensor) -> list:
    images = []
    if tensor.dim() == 3:
        tensor = tensor.unsqueeze(0)
    for t in tensor:
        arr = (t.cpu().numpy() * 255.0).clip(0, 255).astype("uint8")
        images.append(Image.fromarray(arr, mode="RGB"))
    return images

def _pil_to_tensor(pil_img: Image.Image) -> torch.Tensor:
    if pil_img.mode != "RGB":
        pil_img = pil_img.convert("RGB")
    arr = torch.from_numpy(np.array(pil_img).astype("float32") / 255.0)
    return arr.unsqueeze(0)

class NK_AIGC_GPT_Image:
    """
    南光AIGC-GPT-Image图像(API)
    """

    @classmethod
    def INPUT_TYPES(cls):
        # 动态生成输入端口：图像, 图像1, 图像2 ... 图像9
        optional_inputs = {"图像": ("IMAGE",)}
        for i in range(1, 10):
            optional_inputs[f"图像{i}"] = ("IMAGE",)
            
        return {
            "required": {
                "文本提示词": ("STRING", {
                    "multiline": True, 
                    "default": "请描述你希望如何编辑这些参考图…"
                }),
                "API密钥": ("STRING", {
                    "default": ""
                }),
                "模型选择": (["GPT-Image2.0", "GPT-Image2.5", "GPT-Image2.6"], {
                    "default": "GPT-Image2.0"
                }),
                "图像比例": (["1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "21:9"], {
                    "default": "1:1"
                }),
                "分辨率": (["1024", "1536"], {
                    "default": "1024"
                }),
            },
            # 所有图像端口作为可选输入，具体由前端动态控制显示
            "optional": optional_inputs
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("图像",)
    FUNCTION = "run"
    CATEGORY = "南光AIGC/GPT"

    def run(self, 文本提示词, API密钥, 模型选择, 图像比例, 分辨率, **kwargs):
        if OpenAI is None:
            raise RuntimeError("缺少 openai 库，请在终端运行: pip install openai")

        # 1. 遍历收集所有连入的图像（包含 Batch 解包）
        image_files = []
        for i in range(10):
            key = "图像" if i == 0 else f"图像{i}"
            img_tensor = kwargs.get(key)
            
            if img_tensor is not None:
                pil_imgs = _tensor_to_pil(img_tensor)
                for pil_img in pil_imgs:
                    if len(image_files) >= 10:
                        break
                    buf = io.BytesIO()
                    pil_img.save(buf, format="PNG")
                    buf.seek(0)
                    buf.name = f"reference_{len(image_files)}.png"
                    image_files.append(buf)
            if len(image_files) >= 10:
                break

        if not image_files:
            raise ValueError("请至少连接一张参考图像。")

        # 2. 读取参数
        prompt = str(文本提示词).strip()
        api_key = str(API密钥).strip()

        if not api_key:
            raise ValueError("请填写 API 密钥。")
        if not prompt:
            raise ValueError("文本提示词不能为空。")

        model_id = MODEL_MAP.get(模型选择, "gpt-image-2")
        size = SIZE_MAP.get((分辨率, 图像比例), "1024x1024")

        # 3. 调用 API
        client = OpenAI(api_key=api_key)
        try:
            result = client.images.edit(
                model=model_id,
                image=image_files,
                prompt=prompt,
                size=size,
                n=1,
            )
        except Exception as e:
            raise RuntimeError(f"GPT-Image API 调用失败：{e}") from e

        if not result.data or not result.data[0].b64_json:
            raise RuntimeError("API 未返回图像数据。")

        image_bytes = base64.b64decode(result.data[0].b64_json)
        output_pil = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        
        return (_pil_to_tensor(output_pil),)

# ── 注册节点映射 ──
NODE_CLASS_MAPPINGS = {
    "NK_AIGC_GPT_Image": NK_AIGC_GPT_Image,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_GPT_Image": "南光AIGC-GPT-Image图像(API)",
}
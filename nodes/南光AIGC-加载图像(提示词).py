# NK-AIGC-Comfyui/nodes/load_image_prompt_node.py

import os
import folder_paths
import numpy as np
import torch
from PIL import Image, ImageOps
from server import PromptServer
from aiohttp import web

# ── 尝试导入 DeepSeek 兼容客户端 ──────────────────────────
try:
    from openai import OpenAI
    _OPENAI_AVAILABLE = True
except ImportError:
    _OPENAI_AVAILABLE = False


# ── 工具函数：图像张量 ↔ PIL ───────────────────────────────
def _tensor_to_pil(image_tensor: torch.Tensor) -> Image.Image:
    """IMAGE [B,H,W,C] → PIL.Image（取 batch 第一张）"""
    if len(image_tensor.shape) == 4:
        image_tensor = image_tensor[0]
    array = (image_tensor.cpu().numpy() * 255.0).clip(0, 255).astype(np.uint8)
    return Image.fromarray(array)


def _pil_to_tensor(pil_image: Image.Image) -> torch.Tensor:
    """PIL.Image → IMAGE [1,H,W,C]"""
    array = np.array(pil_image.convert("RGB")).astype(np.float32) / 255.0
    return torch.from_numpy(array)[None,]


def _mask_from_alpha(pil_image: Image.Image) -> torch.Tensor:
    """从 alpha 通道生成 MASK [1,H,W]；无 alpha 则返回全零遮罩"""
    if pil_image.mode == "RGBA":
        alpha = np.array(pil_image.split()[-1]).astype(np.float32) / 255.0
    else:
        alpha = np.zeros((pil_image.height, pil_image.width), dtype=np.float32)
    return torch.from_numpy(alpha)[None,]


# ── DeepSeek / 视觉模型 图像反推 ─────────────────────────────
_DEEPSEEK_BASE_URL = "https://api.deepseek.com"
_DEEPSEEK_VISION_MODEL = "deepseek-flash"   # 视觉模型；也可改为 deepseek-chat 如果支持图片


def _reverse_prompt_via_deepseek(
    pil_image: Image.Image,
    api_key: str,
    model: str = _DEEPSEEK_VISION_MODEL,
) -> str:
    """
    调用视觉 API 反推图像描述/提示词。
    返回正向提示词文本；失败时抛出 RuntimeError，由节点捕获并显示中文错误。
    """
    if not _OPENAI_AVAILABLE:
        raise RuntimeError(
            "缺少 openai 库。请执行：pip install openai"
        )
    if not api_key or not api_key.strip():
        raise RuntimeError(
            "未配置 API Key。请在节点中填入密钥，"
            "或设置环境变量 DEEPSEEK_API_KEY。"
        )

    import base64
    import io

    # PIL → base64 data URL
    buffer = io.BytesIO()
    pil_image.convert("RGB").save(buffer, format="PNG")
    b64 = base64.b64encode(buffer.getvalue()).decode("utf-8")
    data_url = f"data:image/png;base64,{b64}"

    client = OpenAI(
        api_key=api_key.strip(),
        base_url=_DEEPSEEK_BASE_URL,
    )

    try:
        response = client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                "请仔细观察这张图片，用中文写出一段高质量的、"
                                "适合 AI 图像生成的正向提示词。"
                                "描述主体、风格、光照、构图、色彩和氛围，"
                                "只输出提示词本身，不要添加解释或标点修饰。"
                            ),
                        },
                        {
                            "type": "image_url",
                            "image_url": {"url": data_url},
                        },
                    ],
                }
            ],
            max_tokens=512,
            temperature=0.7,
        )
        content = (response.choices[0].message.content or "").strip()
        if not content:
            raise RuntimeError("API 返回了空内容。")
        return content
    except Exception as exc:
        raise RuntimeError(f"API 反推失败：{exc}") from exc


# ── 节点类 ────────────────────────────────────────────────
class NKLoadImageWithPrompt:
    """
    南光AIGC-加载图像(提示词)
    加载图像，输出 IMAGE / MASK，可选通过 视觉模型 反推提示词。
    """

    CATEGORY = "南光AIGC/图像"

    @classmethod
    def INPUT_TYPES(cls):
        # 收集 input 目录下的图片文件
        input_dir = folder_paths.get_input_directory()
        files = []
        if os.path.isdir(input_dir):
            for name in sorted(os.listdir(input_dir)):
                full = os.path.join(input_dir, name)
                if os.path.isfile(full) and name.lower().endswith(
                    (".png", ".jpg", ".jpeg", ".webp", ".bmp")
                ):
                    files.append(name)

        return {
            "required": {
                # 这里改为 False，避免 ComfyUI 原生生成 upload 按钮
                "image": (files, {"image_upload": False}) if files else ([""], {}),
            },
            "optional": {
                "enable_reverse": ("BOOLEAN", {"default": False, "label_on": "开启反推", "label_off": "关闭反推"}),
                "api_key": ("STRING", {"default": "", "multiline": False, "password": True}),
                "deepseek_model": (
                    ["doubao-1-5-vision-pro-32k-250115", "deepseek-flash", "deepseek-chat"],
                    {"default": "doubao-1-5-vision-pro-32k-250115"}, # 兼容你截图中的第三方接口模型
                ),
            },
        }

    RETURN_TYPES = ("IMAGE", "MASK", "STRING")
    RETURN_NAMES = ("图像", "遮罩", "提示词")
    FUNCTION = "load_and_prompt"
    OUTPUT_NODE = False

    def load_and_prompt(
        self,
        image: str,
        enable_reverse: bool = False,
        api_key: str = "",
        deepseek_model: str = "doubao-1-5-vision-pro-32k-250115",
    ):
        # ── 加载图片 ──────────────────────────────────────
        image_path = folder_paths.get_annotated_filepath(image)
        if not os.path.isfile(image_path):
            raise FileNotFoundError(f"图像文件不存在：{image_path}")

        pil = Image.open(image_path)
        pil = ImageOps.exif_transpose(pil)  # 修正手机照片方向

        image_tensor = _pil_to_tensor(pil)
        mask_tensor = _mask_from_alpha(pil)

        # ── 反推提示词（可选） ────────────────────────────
        prompt_text = ""
        if enable_reverse:
            # 优先使用节点内填写的 key；否则尝试环境变量
            effective_key = (api_key or "").strip()
            if not effective_key:
                effective_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()

            try:
                prompt_text = _reverse_prompt_via_deepseek(
                    pil, effective_key, deepseek_model
                )
            except Exception as exc:
                # 不中断工作流：将错误写入提示词输出，同时在前端显示
                prompt_text = f"[反推失败] {exc}"
                # 可选：通过 PromptServer 发送 UI 错误提示
                try:
                    PromptServer.instance.send_sync(
                        "nk_aigc_toast",
                        {"type": "error", "message": str(exc)},
                    )
                except Exception:
                    pass

        return (image_tensor, mask_tensor, prompt_text)


# ── 注册映射 ──────────────────────────────────────────────
NODE_CLASS_MAPPINGS = {
    "NKLoadImageWithPrompt": NKLoadImageWithPrompt,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NKLoadImageWithPrompt": "南光AIGC-加载图像(提示词)",
}
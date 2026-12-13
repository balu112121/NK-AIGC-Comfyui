# nodes/南光AIGC-证件照(换背景色).py
import os
import re
import gc
import numpy as np
import torch
import folder_paths
from PIL import Image, ImageFilter

# ── 预设背景色（印刷标准）──────────────────────────────────────
# 证件照蓝底不是 #0000FF，而是接近 #438edb 的印刷蓝
PRESET_BG_COLORS = {
    "白底":   (255, 255, 255),
    "红底":   (255, 0, 0),
    "印刷蓝": (67, 142, 219),    # #438edb
    "深蓝":   (26, 58, 107),
    "浅蓝":   (168, 212, 240),
    "灰底":   (192, 192, 192),
}

# ── BiRefNet 模型注册表 ─────────────────────────────────────
BIREFNET_REPOS = {
    "BiRefNet-portrait":  "ZhengPeng7/BiRefNet-portrait",
    "BiRefNet-general":   "ZhengPeng7/BiRefNet",
    "BiRefNet_lite-2K":   "ZhengPeng7/BiRefNet_lite-2K",
}

_BIREFNET_CACHE = {}


def _tensor2pil(image_tensor: torch.Tensor) -> Image.Image:
    arr = (image_tensor.cpu().numpy() * 255.0).clip(0, 255).astype(np.uint8)
    return Image.fromarray(arr, mode="RGB")


def _pil2tensor(pil_img: Image.Image) -> torch.Tensor:
    arr = np.array(pil_img.convert("RGB")).astype(np.float32) / 255.0
    return torch.from_numpy(arr)[None, ...]


def _mask2tensor(pil_mask: Image.Image) -> torch.Tensor:
    arr = np.array(pil_mask.convert("L")).astype(np.float32) / 255.0
    return torch.from_numpy(arr)[None, ...]


def _parse_hex_color(hex_str: str) -> tuple[int, int, int]:
    s = str(hex_str or "").strip().lstrip("#")
    if re.fullmatch(r"[0-9a-fA-F]{6}", s):
        return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))
    return (255, 255, 255)


def _load_birefnet(model_name: str, cpu_size: int):
    cache_key = (model_name, cpu_size)
    if cache_key in _BIREFNET_CACHE:
        return _BIREFNET_CACHE[cache_key]

    from transformers import AutoModelForImageSegmentation

    repo_id = BIREFNET_REPOS.get(model_name, BIREFNET_REPOS["BiRefNet-portrait"])

    local_root = os.path.join(folder_paths.models_dir, "background_removal", "BiRefNet")
    local_path = os.path.join(local_root, model_name)
    if not os.path.isdir(local_path):
        local_path = None

    model_kwargs = {"trust_remote_code": True}
    if cpu_size > 0 and torch.cuda.is_available():
        gpu_gb = max(2, 8 - min(cpu_size, 8))
        model_kwargs["device_map"] = "auto"
        model_kwargs["max_memory"] = {0: f"{gpu_gb}GB", "cpu": "16GB"}
    else:
        model_kwargs["device_map"] = None

    model = AutoModelForImageSegmentation.from_pretrained(
        local_path or repo_id, **model_kwargs
    )
    model.eval()
    _BIREFNET_CACHE[cache_key] = model
    return model


def _infer_mask(pil_img: Image.Image, model) -> Image.Image:
    """BiRefNet 推理，返回与原图完全同尺寸的软 alpha 蒙版 (PIL L)。

    BiRefNet 内部 split 分块要求宽、高分别能被 wg=30、hg=32 整除，
    这里将缩放后的尺寸向上取整到 30/32 的整数倍，避免 einops 报错。
    """
    device = next(model.parameters()).device
    orig_w, orig_h = pil_img.size

    scale = 1024.0 / max(orig_w, orig_h)
    if scale < 1.0:
        new_w = max(1, int(round(orig_w * scale)))
        new_h = max(1, int(round(orig_h * scale)))
    else:
        new_w, new_h = orig_w, orig_h

    # BiRefNet 分块对齐：宽需被 30 整除、高需被 32 整除
    WG, HG = 30, 32
    new_w = ((new_w + WG - 1) // WG) * WG
    new_h = ((new_h + HG - 1) // HG) * HG

    resized = pil_img.resize((new_w, new_h), Image.Resampling.LANCZOS)

    arr = np.array(resized).astype(np.float32) / 255.0
    mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
    std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
    arr = (arr - mean) / std
    tensor = torch.from_numpy(arr).permute(2, 0, 1).unsqueeze(0).to(device).float()

    with torch.no_grad():
        outputs = model(tensor)
    logits = outputs[-1] if isinstance(outputs, (list, tuple)) else outputs
    if logits.dim() == 4:
        logits = logits.squeeze(1)
    logits = logits.squeeze(0)

    alpha = torch.sigmoid(logits).cpu().numpy()
    alpha_img = Image.fromarray((alpha * 255).astype(np.uint8), mode="L")
    # 关键：插值回原图尺寸，保证下游拿到的蒙版与输入同尺寸
    return alpha_img.resize((orig_w, orig_h), Image.Resampling.BILINEAR)


class NK_AIGC_IDPhotoBackgroundSwap:
    """南光AIGC-证件照(换背景色)：BiRefNet 抠图 + Alpha 混合 + 双轨颜色。

    输出图像尺寸严格等于输入图像尺寸；同时输出宽、高与 '宽x高' 字符串。
    """

    CATEGORY = "南光AIGC/证件照"
    FUNCTION = "swap_background"
    RETURN_TYPES = ("IMAGE", "MASK", "INT", "INT", "STRING")
    RETURN_NAMES = ("image", "alpha_mask", "width", "height", "size_info")

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "image": ("IMAGE",),
                "matting_model": (
                    ["BiRefNet-portrait", "BiRefNet-general", "BiRefNet_lite-2K"],
                    {"default": "BiRefNet-portrait"},
                ),
                "bg_mode": (
                    ["预设颜色", "自定义颜色"],
                    {"default": "预设颜色"},
                ),
                "bg_preset": (
                    list(PRESET_BG_COLORS.keys()),
                    {"default": "印刷蓝"},
                ),
                "bg_custom_color": (
                    "COLOR",
                    {"default": "#438edb"},
                ),
                "mask_threshold": (
                    "FLOAT",
                    {"default": 0.10, "min": 0.0, "max": 1.0, "step": 0.01},
                ),
                "feather_edge": (
                    "INT",
                    {"default": 2, "min": 0, "max": 20, "step": 1},
                ),
                "cpu_size": (
                    "INT",
                    {"default": 0, "min": 0, "max": 8, "step": 1},
                ),
            }
        }

    def swap_background(
        self,
        image,
        matting_model,
        bg_mode,
        bg_preset,
        bg_custom_color,
        mask_threshold,
        feather_edge,
        cpu_size,
    ):
        # 0. 读取原图尺寸（IMAGE 为 [B, H, W, C]）
        batch_size = image.shape[0]
        orig_h, orig_w = int(image.shape[1]), int(image.shape[2])
        size_info = f"{orig_w}x{orig_h}"

        # 1. 解析背景色（双轨）
        if bg_mode == "自定义颜色":
            bg_rgb = _parse_hex_color(bg_custom_color)
        else:
            bg_rgb = PRESET_BG_COLORS.get(bg_preset, (255, 255, 255))

        # 2. 加载模型（带缓存）
        model = _load_birefnet(matting_model, cpu_size)

        out_images = []
        out_masks = []

        for i in range(batch_size):
            pil_src = _tensor2pil(image[i])

            # 3. 抠图（蒙版已还原到原图尺寸）
            alpha = _infer_mask(pil_src, model)

            # 4. 阈值截断
            if mask_threshold > 0:
                arr = np.array(alpha).astype(np.float32) / 255.0
                arr = np.where(arr < mask_threshold, 0.0, arr)
                alpha = Image.fromarray((arr * 255).astype(np.uint8), mode="L")

            # 5. 羽化（不影响尺寸）
            if feather_edge > 0:
                alpha = alpha.filter(ImageFilter.GaussianBlur(feather_edge))

            # 6. Alpha 混合：前景 × α + 背景 × (1-α)
            bg = Image.new("RGB", pil_src.size, bg_rgb)
            composed = Image.composite(pil_src, bg, alpha)

            # 关键尺寸校验：输出必须与原图同尺寸
            if composed.size != (orig_w, orig_h) or alpha.size != (orig_w, orig_h):
                raise RuntimeError(
                    f"证件照换背景尺寸异常：原图 {orig_w}×{orig_h}，"
                    f"输出 {composed.size[0]}×{composed.size[1]}，"
                    f"蒙版 {alpha.size[0]}×{alpha.size[1]}"
                )

            out_images.append(_pil2tensor(composed))
            out_masks.append(_mask2tensor(alpha))

            del pil_src, alpha, bg, composed
            if torch.cuda.is_available():
                torch.cuda.empty_cache()

        if cpu_size > 0 and torch.cuda.is_available():
            gc.collect()
            torch.cuda.empty_cache()

        return (
            torch.cat(out_images, dim=0),
            torch.cat(out_masks, dim=0),
            orig_w,
            orig_h,
            size_info,
        )


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_IDPhotoBackgroundSwap": NK_AIGC_IDPhotoBackgroundSwap,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_IDPhotoBackgroundSwap": "南光AIGC-证件照(换背景色)",
}
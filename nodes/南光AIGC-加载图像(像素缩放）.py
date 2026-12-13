"""南光AIGC-加载图像(像素缩放）：加载图像并按目标总像素等比缩放。"""

import hashlib
import math
import os

import folder_paths
import numpy as np
import torch
from PIL import Image, ImageOps, ImageSequence

import comfy.utils


NODE_ID = "NK_AIGC_LoadImagePixelScale"
NODE_NAME = "南光AIGC-加载图像(像素缩放）"

_UPSCALE_METHODS = {
    "邻近（保留硬边）": "nearest-exact",
    "双线性": "bilinear",
    "区域平均（缩小推荐）": "area",
    "双三次": "bicubic",
    "Lanczos（高质量）": "lanczos",
}


def _target_size(width, height, megapixels, resolution_steps):
    """按 ComfyUI 原生 ImageScaleToTotalPixels 规则计算目标尺寸。"""
    megapixels = float(megapixels)
    resolution_steps = int(resolution_steps)
    if width < 1 or height < 1:
        raise ValueError("原图宽高必须大于 0。")
    if not math.isfinite(megapixels) or megapixels <= 0:
        raise ValueError("目标总像素必须是大于 0 的有限数值。")
    if resolution_steps < 1:
        raise ValueError("分辨率步进必须是大于或等于 1 的整数。")

    total = megapixels * 1024 * 1024
    scale_by = math.sqrt(total / (width * height))
    target_width = max(
        resolution_steps,
        round(width * scale_by / resolution_steps) * resolution_steps,
    )
    target_height = max(
        resolution_steps,
        round(height * scale_by / resolution_steps) * resolution_steps,
    )
    return int(target_width), int(target_height)


def _load_frames(image_path):
    """读取静态图或动图，返回 RGB IMAGE 与反向 Alpha MASK 的 CPU 张量。"""
    output_images = []
    output_masks = []
    frame_size = None

    with Image.open(image_path) as source:
        for source_frame in ImageSequence.Iterator(source):
            frame = ImageOps.exif_transpose(source_frame)
            frame.load()
            rgb = frame.convert("RGB")

            if frame_size is None:
                frame_size = rgb.size
            if rgb.size != frame_size:
                # 与 ComfyUI 原生加载图像一致，忽略动图中尺寸不同的帧。
                continue

            if "A" in frame.getbands():
                alpha = frame.getchannel("A")
            elif "transparency" in frame.info:
                alpha = frame.convert("RGBA").getchannel("A")
            else:
                alpha = None

            image_array = np.asarray(rgb, dtype=np.float32) / 255.0
            output_images.append(torch.from_numpy(image_array.copy()).unsqueeze(0))

            if alpha is None:
                mask_array = np.zeros((rgb.height, rgb.width), dtype=np.float32)
            else:
                alpha_array = np.asarray(alpha, dtype=np.float32) / 255.0
                mask_array = 1.0 - alpha_array
            output_masks.append(torch.from_numpy(mask_array.copy()).unsqueeze(0))

    if not output_images:
        raise ValueError("图像中没有可读取的有效帧。")
    return torch.cat(output_images, dim=0), torch.cat(output_masks, dim=0)


def _scale_image_and_mask(image, mask, upscale_method, target_width, target_height):
    """IMAGE 与 MASK 同步缩放，确保空间尺寸完全一致。"""
    method = _UPSCALE_METHODS.get(upscale_method, upscale_method)
    if method not in set(_UPSCALE_METHODS.values()):
        raise ValueError(f"不支持的缩放算法：{upscale_method}")

    scaled_image = comfy.utils.common_upscale(
        image.movedim(-1, 1),
        target_width,
        target_height,
        method,
        "disabled",
    ).movedim(1, -1)
    scaled_mask = comfy.utils.common_upscale(
        mask.unsqueeze(1),
        target_width,
        target_height,
        method,
        "disabled",
    ).squeeze(1)
    return scaled_image, scaled_mask


class NKAIGCLoadImagePixelScale:
    """加载输入目录图像，按百万像素目标等比缩放，并输出 IMAGE / MASK。"""

    CATEGORY = "南光AIGC/图像"
    RETURN_TYPES = ("IMAGE", "MASK")
    RETURN_NAMES = ("IMAGE", "MASK")
    FUNCTION = "load_image"
    OUTPUT_NODE = False
    DESCRIPTION = (
        "加载图像并按目标总像素等比缩放；保持宽高比，输出尺寸可按指定步进取整。"
        "透明区域遵循 ComfyUI 约定生成反向 Alpha 遮罩。"
    )
    SEARCH_ALIASES = [
        "加载图像",
        "像素缩放",
        "百万像素",
        "分辨率步进",
        "load image pixel scale",
    ]

    @classmethod
    def INPUT_TYPES(cls):
        input_dir = folder_paths.get_input_directory()
        files = []
        if os.path.isdir(input_dir):
            files = [
                name
                for name in os.listdir(input_dir)
                if os.path.isfile(os.path.join(input_dir, name))
            ]
            files = folder_paths.filter_files_content_types(files, ["image"])
        if not files:
            files = [""]

        return {
            "required": {
                "image": (
                    sorted(files),
                    {
                        "image_upload": False,
                        "tooltip": "选择 ComfyUI/input 中的图像，或点击下方按钮上传",
                    },
                ),
                "upscale_method": (
                    list(_UPSCALE_METHODS.keys()),
                    {
                        "default": "Lanczos（高质量）",
                        "tooltip": "图像与遮罩共同使用的插值算法",
                    },
                ),
                "megapixels": (
                    "FLOAT",
                    {
                        "default": 1.0,
                        "min": 0.01,
                        "max": 16.0,
                        "step": 0.01,
                        "tooltip": "目标总像素；1.00 百万像素 = 1024 × 1024 像素的面积",
                    },
                ),
                "resolution_steps": (
                    "INT",
                    {
                        "default": 1,
                        "min": 1,
                        "max": 256,
                        "step": 1,
                        "tooltip": "输出宽、高分别取此数值的整数倍；模型工作流常用 8、16、32 或 64",
                    },
                ),
            }
        }

    @classmethod
    def VALIDATE_INPUTS(cls, image, upscale_method=None, megapixels=None, resolution_steps=None):
        if not image or not folder_paths.exists_annotated_filepath(image):
            return f"无效图像文件：{image or '未选择图像'}"
        method = _UPSCALE_METHODS.get(upscale_method, upscale_method)
        if method is not None and method not in set(_UPSCALE_METHODS.values()):
            return f"不支持的缩放算法：{upscale_method}"
        try:
            if megapixels is not None and resolution_steps is not None:
                _target_size(1, 1, megapixels, resolution_steps)
        except (TypeError, ValueError) as error:
            return str(error)
        return True

    @classmethod
    def IS_CHANGED(cls, image, upscale_method=None, megapixels=None, resolution_steps=None):
        image_path = folder_paths.get_annotated_filepath(image)
        if not os.path.isfile(image_path):
            return f"图像不存在：{image}"
        digest = hashlib.sha256()
        with open(image_path, "rb") as file:
            for block in iter(lambda: file.read(1024 * 1024), b""):
                digest.update(block)
        digest.update(str(upscale_method).encode("utf-8"))
        digest.update(str(megapixels).encode("ascii"))
        digest.update(str(resolution_steps).encode("ascii"))
        return digest.hexdigest()

    def load_image(self, image, upscale_method, megapixels, resolution_steps):
        if not image:
            raise ValueError("请先选择或上传一张图像。")
        image_path = folder_paths.get_annotated_filepath(image)
        if not os.path.isfile(image_path):
            raise FileNotFoundError(f"图像文件不存在：{image_path}")

        try:
            image_tensor, mask_tensor = _load_frames(image_path)
        except Exception as error:
            raise RuntimeError(f"图像读取失败：{image}；{error}") from error

        target_width, target_height = _target_size(
            image_tensor.shape[2],
            image_tensor.shape[1],
            megapixels,
            resolution_steps,
        )
        if target_width == image_tensor.shape[2] and target_height == image_tensor.shape[1]:
            return image_tensor, mask_tensor

        return _scale_image_and_mask(
            image_tensor,
            mask_tensor,
            upscale_method,
            target_width,
            target_height,
        )


NODE_CLASS_MAPPINGS = {NODE_ID: NKAIGCLoadImagePixelScale}
NODE_DISPLAY_NAME_MAPPINGS = {NODE_ID: NODE_NAME}

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]

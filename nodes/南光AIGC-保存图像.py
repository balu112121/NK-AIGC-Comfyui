"""南光AIGC-保存图像 节点

- 出图一律直接写进 output 目录（带工作流元数据），没有自动保存开关。
- 分镜多图：每次执行只把图交给前端，画廊按到达顺序追加。
- 每张图的结果里带 w / h。
"""
from __future__ import annotations

import json
import os
import uuid
from collections import OrderedDict
from io import BytesIO

import folder_paths
import numpy as np
from comfy.cli_args import args
from PIL import Image
from PIL.PngImagePlugin import PngInfo

NODE_CATEGORY = "南光AIGC/工作台"
DEFAULT_PREFIX = "南光AIGC/南光AIGC"
UI_IMAGES = "nanko_images"


def _tensor_to_pil(tensor) -> Image.Image:
    array = 255.0 * tensor.cpu().numpy()
    return Image.fromarray(np.clip(array, 0, 255).astype(np.uint8))


# ==============================================================================
# 素材入库的临时缓存
# ==============================================================================
PENDING_LIMIT = 30
_PENDING: "OrderedDict[str, bytes]" = OrderedDict()


def _remember(tensor) -> str:
    buffer = BytesIO()
    _tensor_to_pil(tensor).save(buffer, format="PNG", compress_level=4)
    token = uuid.uuid4().hex
    _PENDING[token] = buffer.getvalue()
    while len(_PENDING) > PENDING_LIMIT:
        _PENDING.popitem(last=False)
    return token


def get_pending(token: str) -> bytes | None:
    return _PENDING.get(token)


def drop_pending(token: str) -> None:
    _PENDING.pop(token, None)


def _build_metadata(prompt, extra_pnginfo):
    if args.disable_metadata:
        return None
    metadata = PngInfo()
    if prompt is not None:
        metadata.add_text("prompt", json.dumps(prompt))
    if extra_pnginfo is not None:
        for key, value in extra_pnginfo.items():
            metadata.add_text(key, json.dumps(value))
    return metadata


def _save_tensors(images, prefix, metadata):
    height, width = int(images[0].shape[0]), int(images[0].shape[1])
    full_folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
        prefix, folder_paths.get_output_directory(), width, height
    )
    results = []
    for tensor in images:
        name = f"{filename}_{counter:05}_.png"
        _tensor_to_pil(tensor).save(
            os.path.join(full_folder, name), pnginfo=metadata, compress_level=4
        )
        results.append({
            "filename": name,
            "subfolder": subfolder,
            "type": "output",
            "w": int(tensor.shape[1]),
            "h": int(tensor.shape[0]),
        })
        counter += 1
    return results


class NK_SaveImage:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE",),
                "filename_prefix": ("STRING", {"default": DEFAULT_PREFIX}),
            },
            "hidden": {"prompt": "PROMPT", "extra_pnginfo": "EXTRA_PNGINFO"},
        }

    RETURN_TYPES = ()
    FUNCTION = "execute"
    CATEGORY = NODE_CATEGORY
    OUTPUT_NODE = True

    def execute(self, images, filename_prefix=DEFAULT_PREFIX, prompt=None, extra_pnginfo=None):
        metadata = _build_metadata(prompt, extra_pnginfo)
        results = _save_tensors(images, filename_prefix or DEFAULT_PREFIX, metadata)
        if len(images) == 1:
            results[0]["assetToken"] = _remember(images[0])
        return {"ui": {UI_IMAGES: results}}


NODE_CLASS_MAPPINGS = {"NK_SaveImage": NK_SaveImage}
NODE_DISPLAY_NAME_MAPPINGS = {"NK_SaveImage": "南光AIGC-保存图像"}

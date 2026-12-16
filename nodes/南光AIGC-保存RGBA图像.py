# NK-AIGC-Comfyui/nodes/南光AIGC-保存RGBA图像.py

import os
import re
import json
import numpy as np
import torch
from PIL import Image, PngImagePlugin
import folder_paths

CATEGORY = "南光AIGC/PNG"


class NK_AIGC_SaveRGBAImage:
    """
    南光AIGC-保存RGBA图像

    输入：图像 IMAGE
    输出：Images IMAGE（原图像透传，方便继续串联）
    组件：
      - 文件名前缀，默认：南光AIGC
      - 文件格式，默认：png

    说明：
      - 输入为 RGBA 时保存为 RGBA PNG，保留 Alpha 透明通道；
      - 输入为 RGB 时保存为 RGB PNG；
      - 文件保存到 ComfyUI/output 目录，自动追加序号防止覆盖。
    """

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "图像": ("IMAGE",),
                "文件名前缀": ("STRING", {
                    "default": "南光AIGC",
                    "multiline": False,
                }),
                "文件格式": (["png"], {
                    "default": "png",
                }),
            }
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("Images",)
    FUNCTION = "save_rgba"
    CATEGORY = CATEGORY
    OUTPUT_NODE = True

    def save_rgba(
        self,
        图像,
        文件名前缀="南光AIGC",
        文件格式="png",
        unique_id=None,
        extra_pnginfo=None,
    ):
        output_dir = folder_paths.get_output_directory()

        # 文件名前缀清洗：保留中文，替换 Windows 非法字符
        prefix = (文件名前缀 or "南光AIGC").strip() or "南光AIGC"
        prefix = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", prefix)

        # 统一转成 numpy batch
        if isinstance(图像, torch.Tensor):
            batch = 图像.detach().cpu().numpy()
        else:
            batch = np.asarray(图像)

        if batch.ndim == 3:
            batch = batch[None, ...]

        if batch.ndim != 4:
            raise ValueError(
                f"[NK-AIGC] 保存RGBA图像：输入图像维度应为 [B,H,W,C]，实际为 {batch.shape}"
            )

        height, width = int(batch.shape[1]), int(batch.shape[2])

        full_output_folder, filename, counter, subfolder, filename_prefix = (
            folder_paths.get_save_image_path(
                prefix, output_dir, width, height
            )
        )
        os.makedirs(full_output_folder, exist_ok=True)

        saved_images = []

        for i in range(batch.shape[0]):
            arr = batch[i]

            # float 0~1 -> uint8 0~255；已经是 uint8 则直接裁剪
            if arr.dtype != np.uint8:
                arr = np.clip(arr * 255.0, 0, 255).astype(np.uint8)
            else:
                arr = np.clip(arr, 0, 255).astype(np.uint8)

            if arr.ndim == 2:
                # 单通道灰度
                img = Image.fromarray(arr, mode="L")
            else:
                channels = arr.shape[-1]
                if channels == 4:
                    # RGBA：保留 Alpha
                    img = Image.fromarray(arr, mode="RGBA")
                elif channels == 3:
                    img = Image.fromarray(arr, mode="RGB")
                elif channels == 2:
                    img = Image.fromarray(arr, mode="LA")
                elif channels == 1:
                    img = Image.fromarray(arr[..., 0], mode="L")
                else:
                    # 其他通道数兜底取前 3 通道
                    img = Image.fromarray(arr[..., :3], mode="RGB")

            file_name = f"{filename}_{counter:05}_.png"
            file_path = os.path.join(full_output_folder, file_name)

            # 写入工作流元数据，便于回看工作流
            pnginfo = PngImagePlugin.PngInfo()
            if isinstance(extra_pnginfo, dict):
                for key, value in extra_pnginfo.items():
                    try:
                        pnginfo.add_text(
                            str(key),
                            json.dumps(value, ensure_ascii=False)
                        )
                    except Exception:
                        pass

            img.save(file_path, format="PNG", pnginfo=pnginfo)

            saved_images.append({
                "filename": file_name,
                "subfolder": subfolder,
                "type": "output",
            })

            print(f"[NK-AIGC] 保存RGBA图像: {file_path}")
            counter += 1

        # 输出原图像，保证可继续串联；同时返回 UI 信息给前端显示文件名
        return {
            "ui": {
                "images": saved_images,
            },
            "result": (图像,),
        }


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_SaveRGBAImage": NK_AIGC_SaveRGBAImage,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_SaveRGBAImage": "南光AIGC-保存RGBA图像",
}
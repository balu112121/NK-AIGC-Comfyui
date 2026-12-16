# nodes/南光AIGC-BEN3移除背景.py
"""
南光AIGC-BEN3移除背景（子节点）— 自包含版
- 后端使用 rembg，自动回退，无需外部 BEN3 插件
- 模型预设：ben3.safetensors（内部映射为 rembg 的 ben2）、ben2、birefnet-general
- 反转遮罩开关：False = 移除背景（默认），True = 保留背景
- 输出 RGBA 透明图像
CATEGORY = "南光AIGC/PNG"
"""

import os
import numpy as np
import torch
from PIL import Image
import folder_paths

# ── 尝试导入 rembg ──────────────────────────────────────
try:
    from rembg import remove, new_session
    _REMBG_AVAILABLE = True
except ImportError:
    _REMBG_AVAILABLE = False

# 会话缓存，避免每次推理都重新加载模型
_SESSION_CACHE = {}


class NK_AIGC_BEN3RemoveBackground:
    CATEGORY = "南光AIGC/PNG"

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "image": ("STRING", {"default": "", "multiline": False}),
                "model_preset": (
                    ["ben3.safetensors", "ben2", "birefnet-general", "isnet-general-use"],
                    {"default": "ben3.safetensors"},
                ),
                "invert_mask": (
                    "BOOLEAN",
                    {"default": False, "label_on": "保留背景", "label_off": "移除背景"},
                ),
            },
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("image",)
    FUNCTION = "remove_background"

    def remove_background(self, image, model_preset, invert_mask):
        # 1. 加载图像
        if not image:
            raise ValueError("请先通过前端上传或选择图像。")
        input_dir = folder_paths.get_input_directory()
        image_path = os.path.join(input_dir, image)
        if not os.path.exists(image_path):
            raise FileNotFoundError(f"找不到图像：{image_path}")

        pil_img = Image.open(image_path).convert("RGB")
        img_tensor = torch.from_numpy(np.array(pil_img)).float() / 255.0
        img_tensor = img_tensor.unsqueeze(0)  # (1, H, W, 3)

        # 2. 获取遮罩（主体为白色，背景为黑色）
        mask = self._get_mask(pil_img, img_tensor, model_preset)

        # 3. 反转遮罩（可选）
        # invert_mask=False → 保留主体（移除背景）
        # invert_mask=True  → 保留背景（反转遮罩）
        if invert_mask:
            mask = 1.0 - mask

        # 4. 合并 Alpha：RGB + mask → RGBA
        alpha = mask.unsqueeze(-1)  # (1, H, W, 1)
        rgba = torch.cat([img_tensor, alpha], dim=-1)  # (1, H, W, 4)

        return (rgba,)

    # ── 遮罩获取逻辑 ────────────────────────────────────
    def _get_mask(self, pil_img, img_tensor, model_preset):
        if not _REMBG_AVAILABLE:
            raise RuntimeError(
                "未安装 rembg。请在 ComfyUI 的 Python 环境中执行：\n"
                "pip install rembg\n"
                "安装后重启 ComfyUI。"
            )

        # 将预设映射到 rembg 模型名
        rembg_model = self._map_preset_to_rembg(model_preset)

        try:
            return self._rembg_mask(pil_img, img_tensor, rembg_model)
        except Exception as e:
            print(f"[NK-AIGC] rembg 推理失败（{rembg_model}）：{e}")
            # 最终回退：使用 isnet-general-use
            if rembg_model != "isnet-general-use":
                print("[NK-AIGC] 回退到 isnet-general-use。")
                return self._rembg_mask(pil_img, img_tensor, "isnet-general-use")
            raise

    def _map_preset_to_rembg(self, model_preset):
        """ben3.safetensors 内部映射到 ben2（rembg 不支持 BEN3 时）。"""
        if model_preset == "ben3.safetensors":
            return "ben2"
        return model_preset

    def _rembg_mask(self, pil_img, img_tensor, model_name):
        session = _SESSION_CACHE.get(model_name)
        if session is None:
            session = new_session(model_name)
            _SESSION_CACHE[model_name] = session

        # rembg 的 remove 可以返回遮罩（only_mask=True）
        mask_pil = remove(pil_img, session=session, only_mask=True)
        mask_np = np.array(mask_pil).astype(np.float32) / 255.0
        mask = torch.from_numpy(mask_np).unsqueeze(0)  # (1, H, W)

        # 确保遮罩尺寸与输入图像一致
        if mask.shape[1:] != img_tensor.shape[1:3]:
            mask = torch.nn.functional.interpolate(
                mask.unsqueeze(1),
                size=img_tensor.shape[1:3],
                mode="bilinear",
                align_corners=False,
            ).squeeze(1)

        return mask


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_BEN3RemoveBackground": NK_AIGC_BEN3RemoveBackground,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_BEN3RemoveBackground": "南光AIGC-BEN3移除背景",
}
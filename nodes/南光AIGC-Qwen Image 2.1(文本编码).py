# NK-AIGC-Comfyui/nodes/qwen_image_2_1_text_encode.py

import torch
import torch.nn.functional as F

from comfy_extras.nodes_qwen import TextEncodeQwenImage21


IMAGE_SIZE_PRESETS = {
    "1:1 (Square)":               (1024, 1024),
    "2:3 (Portrait Photo)":       (832,  1248),
    "3:2 (Photo)":                (1248, 832),
    "3:4 (Portrait Standard)":    (864,  1152),
    "4:3 (Standard)":             (1152, 864),
    "16:9 (Widescreen)":          (1280, 720),
    "9:16 (Portrait Widescreen)": (720,  1280),
    "21:9 (Ultrawide)":           (1680, 720),
}
IMAGE_SIZE_OPTIONS = list(IMAGE_SIZE_PRESETS.keys())


class NK_AIGC_QwenImage21TextEncode:

    @classmethod
    def INPUT_TYPES(cls):
        optional_images = {f"image_{i}": ("IMAGE",) for i in range(1, 11)}

        return {
            "required": {
                "clip": ("CLIP",),
                "vae": ("VAE",),
                "positive": ("STRING", {
                    "multiline": True,
                    "default": "",
                    "display_name": "Positive 提示词",
                }),
                "negative": ("STRING", {
                    "multiline": True,
                    "default": "",
                    "display_name": "Negative 提示词",
                }),
                "latent_width": ("INT", {
                    "default": 1024, "min": 64, "max": 4096, "step": 16,
                    "display_name": "Latent宽度",
                }),
                "latent_height": ("INT", {
                    "default": 1024, "min": 64, "max": 4096, "step": 16,
                    "display_name": "Latent高度",
                }),
                "mode": (["预设比例", "自定义"], {
                    "default": "预设比例",
                    "display_name": "模式",
                }),
                "image_size": (IMAGE_SIZE_OPTIONS, {
                    "default": "1:1 (Square)",
                    "display_name": "图像尺寸",
                }),
            },
            "optional": {
                "mask": ("MASK",),
                **optional_images,
            },
        }

    RETURN_TYPES = ("CONDITIONING", "CONDITIONING", "LATENT")
    RETURN_NAMES = ("Positive", "Negative", "Latent")
    FUNCTION = "encode"
    CATEGORY = "南光AIGC/千问"

    def encode(self, clip, vae, positive, negative,
               latent_width, latent_height, mode, image_size,
               mask=None, **kwargs):
        # ── 构建 images 字典（键名与原生编码器约定一致：image_1, image_2, ...） ──
        images_dict = {}
        for i in range(1, 11):
            img = kwargs.get(f"image_{i}")
            if img is not None:
                images_dict[f"image_{i}"] = img

        # ── MASK 转为 RGB 图像，作为额外参考图注入 image_11 槽位 ──
        if mask is not None:
            if mask.dim() == 2:
                mask = mask.unsqueeze(0)
            mask_rgb = mask.unsqueeze(-1).repeat(1, 1, 1, 3)
            images_dict["image_11"] = mask_rgb

        # ── 确定 Latent 尺寸 ──
        if mode == "预设比例":
            width, height = IMAGE_SIZE_PRESETS.get(image_size, (1024, 1024))
        else:
            width, height = int(latent_width), int(latent_height)

        width  = max((width  // 16) * 16, 64)
        height = max((height // 16) * 16, 64)

        # ── 调用原生 Qwen-Image 2.1 文本编码器 ──
        pos_cond, neg_cond, _ = TextEncodeQwenImage21.execute(
            clip=clip,
            vae=vae,
            prompt=positive,
            negative_prompt=negative,
            resolution=0,
            images=images_dict if images_dict else None,
        )

        # ── 构建原生 64 通道 Latent（16× 下采样） ──
        device = clip.patcher.model.device if hasattr(clip, "patcher") else "cpu"
        latent_64ch = torch.zeros(
            [1, 64, height // 16, width // 16],
            dtype=torch.float32,
            device=device,
        )

        # ── 强制 64ch → 4ch 标准 Latent ──
        latent_4ch = self._convert_to_4ch(latent_64ch)

        return (pos_cond, neg_cond, {"samples": latent_4ch})

    @staticmethod
    def _convert_to_4ch(latent_64ch):
        """
        Qwen-Image 2.1 的 64 通道 / 16× latent → 标准 4 通道 / 8× latent。

        1. 通道投影：64 通道分 4 组，每组 16 通道取均值
        2. 空间上采样：H,W 各 ×2，使下采样从 16× 变为 8×
        """
        b, c, h, w = latent_64ch.shape
        assert c == 64, f"预期 64 通道，实际得到 {c}"

        grouped = latent_64ch.view(b, 4, 16, h, w)
        latent_4ch = grouped.mean(dim=2)

        latent_4ch = F.interpolate(
            latent_4ch,
            scale_factor=2,
            mode="bilinear",
            align_corners=False,
        )
        return latent_4ch


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_QwenImage21TextEncode": NK_AIGC_QwenImage21TextEncode,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_QwenImage21TextEncode": "南光AIGC-Qwen Image 2.1(文本编码)",
}
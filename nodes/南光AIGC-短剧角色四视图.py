# -*- coding: utf-8 -*-
"""
南光AIGC - 短剧角色四视图节点
NK-AIGC-Comfyui 插件子节点

功能说明：
    图生图（img2img）生成角色四视图（正面 / 背面 / 侧面 / 特写等）。

    模型、CLIP、VAE 全部内置在节点内部，通过文件名下拉框选择，
    无需在外部搭建任何节点（无需 CheckpointLoader / UNETLoader / CLIPLoader / VAELoader）。

    节点内部完整流程：
        1. 加载「角色人像图」与「四视姿势图」；
        2. 按视图布局拼接为一张参考底图（画布尺寸自动对齐模型下采样倍率）；
        3. 内部加载 UNet / CLIP / VAE 三个模型；
        4. 编码内置提示词，将参考底图用 VAE 编码为 latent；
        5. 通过 KSampler 进行图生图重绘（受「去噪强度」控制）；
        6. VAE 解码输出「角色四视图」。

    默认针对 Qwen-Image 2.1（FLUX 模型 + WanVAE）优化：
        - CLIP 类型 qwen_image
        - CFG 建议 1.0，采样器 euler / simple
"""

import torch
import numpy as np

import comfy.samplers
import comfy.model_management
import comfy.sd
import comfy.utils
import folder_paths

# 节点类别（严格遵循规范）
CATEGORY = "南光AIGC/短剧"


def _file_list(*folders):
    """列出指定模型目录下的文件名（去重排序）。"""
    files = []
    for folder in folders:
        try:
            files.extend(folder_paths.get_filename_list(folder))
        except Exception:
            pass
    return sorted(set(files))


def _to_tensor(image):
    """将任意输入图像统一转换为 [B, H, W, C] 的 torch.Tensor（float32，0~1）。"""
    if image is None:
        return None
    if isinstance(image, np.ndarray):
        image = torch.from_numpy(image.copy())
    if not isinstance(image, torch.Tensor):
        raise TypeError("输入图像类型不支持，期望 IMAGE / numpy / torch.Tensor")

    if image.dim() == 3:
        image = image.unsqueeze(0)
    elif image.dim() != 4:
        raise ValueError(f"输入图像维度异常：{image.dim()}")

    if image.dtype != torch.float32:
        image = image.float()
    if image.max() > 1.5:
        image = image / 255.0
    image = image.clamp(0.0, 1.0)

    if image.shape[1] == 3 or image.shape[1] == 4:
        image = image.permute(0, 2, 3, 1)

    return image


def _resize(image, h, w):
    """将 [B, H, W, C] 图像缩放到指定尺寸（双线性插值）。"""
    if image.shape[1] == h and image.shape[2] == w:
        return image
    x = image.permute(0, 3, 1, 2)
    x = torch.nn.functional.interpolate(
        x, size=(h, w), mode="bilinear", align_corners=False
    )
    return x.permute(0, 2, 3, 1)


def _pad_to_size(image, h, w):
    """将图像居中填充到指定尺寸（黑色填充）。"""
    b, ih, iw, c = image.shape
    canvas = torch.zeros((b, h, w, c), dtype=image.dtype, device=image.device)
    th = min(ih, h)
    tw = min(iw, w)
    oy = (h - th) // 2
    ox = (w - tw) // 2
    canvas[:, oy:oy + th, ox:ox + tw] = image[:, :th, :tw]
    return canvas


def _fit_into(image, h, w):
    """等比缩放 + 居中填充，使图像完整放入目标尺寸框内。"""
    b, ih, iw, c = image.shape
    scale = min(h / ih, w / iw)
    nh = max(1, int(round(ih * scale)))
    nw = max(1, int(round(iw * scale)))
    image = _resize(image, nh, nw)
    return _pad_to_size(image, h, w)


def _align_multiple(value, multiple=16):
    """将尺寸对齐到 multiple 的整数倍（向上取整，最小 multiple）。"""
    value = int(value)
    return max(multiple, ((value + multiple - 1) // multiple) * multiple)


class NKAIGCCharacterTurnaround:
    """南光AIGC - 短剧角色四视图节点（模型/CLIP/VAE 全内置）。"""

    # 内置的正向 / 负向提示词（用户无需填写）
    _POSITIVE = (
        "character design sheet, turnaround, multiple views, "
        "front view, back view, side view, head portrait, "
        "detail close-up, full body, same character, "
        "consistent design, costume reference, high quality, detailed"
    )
    _NEGATIVE = (
        "low quality, blurry, deformed, bad anatomy, extra limbs, "
        "missing limbs, inconsistent character, different faces, watermark"
    )

    @classmethod
    def INPUT_TYPES(cls):
        unet_files = _file_list("diffusion_models", "checkpoints") or ["未找到模型文件"]
        clip_files = _file_list("text_encoders", "clip") or ["未找到模型文件"]
        vae_files = _file_list("vae") or ["未找到模型文件"]

        if hasattr(comfy.sd, "CLIPType"):
            clip_types = [m.name.lower() for m in comfy.sd.CLIPType]
        else:
            clip_types = ["stable_diffusion", "stable_cascade", "sd3", "flux", "qwen_image"]
        default_clip_type = "qwen_image" if "qwen_image" in clip_types else clip_types[0]

        return {
            "required": {
                "unet模型": (unet_files,),
                "clip模型": (clip_files,),
                "clip类型": (clip_types, {"default": default_clip_type}),
                "vae模型": (vae_files,),
                "角色人像图": ("IMAGE",),
                "四视姿势图": ("IMAGE",),
                "视图布局": (["三视图（横板）", "头部特写+三视图（横板）", "局部特写+全身正视图（竖版）"], {
                    "default": "三视图（横板）",
                }),
                "正向提示词": ("STRING", {
                    "default": "",
                    "multiline": True,
                    "placeholder": "留空则使用内置默认正向提示词",
                }),
                "负向提示词": ("STRING", {
                    "default": "",
                    "multiline": True,
                    "placeholder": "留空则使用内置默认负向提示词",
                }),
                "画布宽度": ("INT", {
                    "default": 1024,
                    "min": 256,
                    "max": 4096,
                    "step": 64,
                }),
                "画布高度": ("INT", {
                    "default": 1024,
                    "min": 256,
                    "max": 4096,
                    "step": 64,
                }),
                "采样步数": ("INT", {
                    "default": 20,
                    "min": 1,
                    "max": 10000,
                    "step": 1,
                }),
                "CFG": ("FLOAT", {
                    "default": 1.0,
                    "min": 0.0,
                    "max": 100.0,
                    "step": 0.1,
                }),
                "采样器": (comfy.samplers.KSampler.SAMPLERS,),
                "调度器": (comfy.samplers.KSampler.SCHEDULERS,),
                "去噪强度": ("FLOAT", {
                    "default": 0.75,
                    "min": 0.0,
                    "max": 1.0,
                    "step": 0.05,
                }),
                "种子": ("INT", {
                    "default": 0,
                    "min": 0,
                    "max": 0xFFFFFFFFFFFFFFFF,
                }),
            },
        }

    RETURN_TYPES = ("IMAGE", "IMAGE")
    RETURN_NAMES = ("角色四视图", "参考底图")
    FUNCTION = "generate"
    CATEGORY = CATEGORY
    OUTPUT_NODE = False

    # ------------------------------------------------------------------
    # 模型加载（与「南光图像生成」节点保持一致的成熟写法）
    # ------------------------------------------------------------------
    def _load_models(self, unet_name, clip_name, clip_type, vae_name):
        unet_path = None
        for folder in ("diffusion_models", "checkpoints"):
            p = folder_paths.get_full_path(folder, unet_name)
            if p:
                unet_path = p
                break
        if not unet_path:
            raise RuntimeError(f"[南光AIGC] 找不到 UNet 模型文件：{unet_name}")

        clip_path = None
        for folder in ("text_encoders", "clip"):
            p = folder_paths.get_full_path(folder, clip_name)
            if p:
                clip_path = p
                break
        if not clip_path:
            raise RuntimeError(f"[南光AIGC] 找不到 CLIP 模型文件：{clip_name}")

        vae_path = folder_paths.get_full_path("vae", vae_name)
        if not vae_path:
            raise RuntimeError(f"[南光AIGC] 找不到 VAE 模型文件：{vae_name}")

        # UNet / diffusion model
        model = None
        if hasattr(comfy.sd, "load_diffusion_model"):
            try:
                model = comfy.sd.load_diffusion_model(unet_path)
            except Exception:
                model = None
        if model is None:
            model = comfy.sd.load_unet(unet_path)

        # CLIP（文本编码器）
        clip_type_enum = comfy.sd.CLIPType.STABLE_DIFFUSION
        if hasattr(comfy.sd, "CLIPType"):
            for member in comfy.sd.CLIPType:
                if member.name.lower() == clip_type.lower():
                    clip_type_enum = member
                    break

        try:
            clip = comfy.sd.load_clip(ckpt_paths=[clip_path], clip_type=clip_type_enum)
        except TypeError:
            try:
                clip = comfy.sd.load_clip([clip_path], type=clip_type_enum)
            except Exception:
                clip = comfy.sd.load_clip([clip_path])

        # VAE
        vae_sd = comfy.utils.load_torch_file(vae_path, safe_load=True)
        vae = comfy.sd.VAE(sd=vae_sd)

        return model, clip, vae

    def _encode_prompts(self, clip, positive, negative):
        """用内置提示词编码出 conditioning。"""
        positive = positive or "masterpiece, best quality"
        negative = negative or "low quality, worst quality"
        try:
            if hasattr(clip, "encode_from_tokens_scheduled"):
                pos_tokens = clip.tokenize(positive)
                neg_tokens = clip.tokenize(negative)
                pos_cond = clip.encode_from_tokens_scheduled(pos_tokens)
                neg_cond = clip.encode_from_tokens_scheduled(neg_tokens)
            else:
                pos_cond = clip.encode(positive)
                neg_cond = clip.encode(negative)
        except Exception:
            pos_cond = clip.encode(positive)
            neg_cond = clip.encode(negative)
        return pos_cond, neg_cond

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------
    def generate(self, unet模型, clip模型, clip类型, vae模型,
                 角色人像图, 四视姿势图, 视图布局, 正向提示词, 负向提示词,
                 画布宽度, 画布高度,
                 采样步数, CFG, 采样器, 调度器, 去噪强度, 种子):
        # 1. 统一输入为 tensor
        portrait = _to_tensor(角色人像图)
        pose = _to_tensor(四视姿势图)

        if portrait is None and pose is None:
            raise ValueError("至少需要提供「角色人像图」或「四视姿势图」其中一个输入")

        # 2. 加载模型 / CLIP / VAE（全内置）
        model, clip, vae = self._load_models(unet模型, clip模型, clip类型, vae模型)
        comfy.model_management.load_models_gpu([model])
        device = model.load_device

        # 3. 画布尺寸对齐到 VAE 下采样倍率（避免 WanVAE 3D 卷积报错）
        try:
            downscale = int(vae.spacial_compression_encode())
        except Exception:
            downscale = 16
        w = _align_multiple(画布宽度, downscale)
        h = _align_multiple(画布高度, downscale)

        # 4. 拼接参考底图
        ref = self._build_turnaround_reference(portrait, pose, 视图布局, w, h, device)

        # 5. VAE 编码参考底图（[B,H,W,C] -> [B,C,H,W]）
        ref_bchw = ref[:, :, :, :3].permute(0, 3, 1, 2).contiguous().to(device)
        raw_latent = vae.encode(ref_bchw)
        if isinstance(raw_latent, dict):
            latent_image = raw_latent["samples"]
        else:
            latent_image = raw_latent

        # 6. 编码提示词（用户填写优先，留空则回退内置默认）
        positive_text = (正向提示词 or "").strip() or self._POSITIVE
        negative_text = (负向提示词 or "").strip() or self._NEGATIVE
        positive_cond, negative_cond = self._encode_prompts(clip, positive_text, negative_text)

        # 7. 图生图采样
        denoise = float(np.clip(去噪强度, 0.0, 1.0))
        steps = max(1, int(采样步数))

        sampler = comfy.samplers.KSampler(
            model,
            steps=steps,
            device=device,
            sampler=采样器,
            scheduler=调度器,
            denoise=denoise,
        )

        generator = torch.Generator(device="cpu").manual_seed(int(种子))
        noise = torch.randn(
            latent_image.shape,
            dtype=latent_image.dtype,
            layout=latent_image.layout,
            generator=generator,
            device="cpu",
        ).to(latent_image.device)

        samples = sampler.sample(
            noise,
            positive_cond,
            negative_cond,
            cfg=CFG,
            latent_image=latent_image,
            seed=int(种子),
        )

        # 8. VAE 解码
        result_bchw = vae.decode(samples)
        if result_bchw.ndim == 5:
            if result_bchw.shape[1] > 3 and result_bchw.shape[2] == 1:
                result_bchw = result_bchw.squeeze(2)
            else:
                result_bchw = result_bchw[:, 0, :, :, :]

        result = result_bchw.permute(0, 2, 3, 1)  # [B, H, W, C]
        result = result.clamp(0.0, 1.0)

        # 9. 返回
        return (result, ref)

    # ------------------------------------------------------------------
    # 参考底图拼接逻辑
    # ------------------------------------------------------------------
    def _build_turnaround_reference(self, portrait, pose, layout, w, h, device):
        if layout == "三视图（横板）":
            return self._build_three_view(portrait, pose, w, h, device)
        elif layout == "头部特写+三视图（横板）":
            return self._build_head_three_view(portrait, pose, w, h, device)
        else:  # 局部特写+全身正视图（竖版）
            return self._build_detail_fullbody(portrait, pose, w, h, device)

    def _build_three_view(self, portrait, pose, w, h, device):
        sub_h, sub_w = h, w // 3
        slots = [None, None, None]

        if portrait is not None:
            slots[0] = _fit_into(portrait[:1].to(device), sub_h, sub_w)

        if pose is not None:
            p = _fit_into(pose[:1].to(device), sub_h, sub_w)
            b, ph, pw, c = p.shape
            for i in range(3):
                x0 = i * pw // 3
                x1 = (i + 1) * pw // 3
                seg = _fit_into(p[:, :, x0:x1, :], sub_h, sub_w)
                if slots[i] is None:
                    slots[i] = seg
                else:
                    slots[i] = slots[i] * 0.5 + seg * 0.5

        for i in range(3):
            if slots[i] is None:
                slots[i] = torch.zeros((1, sub_h, sub_w, 3), dtype=torch.float32, device=device)

        return torch.cat(slots, dim=2)

    def _build_head_three_view(self, portrait, pose, w, h, device):
        sub_h, sub_w = h, w // 4
        slots = [None, None, None, None]

        if portrait is not None:
            p = portrait[:1].to(device)
            head = self._crop_ratio(p, top=0.0, bottom=0.45)
            slots[0] = _fit_into(head, sub_h, sub_w)
        elif pose is not None:
            p = pose[:1].to(device)
            head = self._crop_ratio(p, top=0.0, bottom=0.45)
            slots[0] = _fit_into(head, sub_h, sub_w)

        if pose is not None:
            p = _fit_into(pose[:1].to(device), sub_h, sub_w)
            b, ph, pw, c = p.shape
            for i in range(3):
                x0 = i * pw // 3
                x1 = (i + 1) * pw // 3
                seg = _fit_into(p[:, :, x0:x1, :], sub_h, sub_w)
                slots[i + 1] = seg
        elif portrait is not None:
            p = _fit_into(portrait[:1].to(device), sub_h, sub_w)
            for i in range(3):
                slots[i + 1] = p

        for i in range(4):
            if slots[i] is None:
                slots[i] = torch.zeros((1, sub_h, sub_w, 3), dtype=torch.float32, device=device)

        return torch.cat(slots, dim=2)

    def _build_detail_fullbody(self, portrait, pose, w, h, device):
        top_h, bottom_h = h * 2 // 3, h // 3
        row_h = top_h // 3

        row1 = self._make_strip(portrait, pose, row_h, w, device, mode="head_bust", cells=1)
        row2 = self._make_strip(pose, portrait, row_h, w, device, mode="head_angles", cells=5)
        row3 = self._make_strip(pose, portrait, row_h, w, device, mode="details", cells=6)
        top = torch.cat([row1, row2, row3], dim=1)

        if portrait is not None:
            full = _fit_into(portrait[:1].to(device), bottom_h, w)
        elif pose is not None:
            full = _fit_into(pose[:1].to(device), bottom_h, w)
        else:
            full = torch.zeros((1, bottom_h, w, 3), dtype=torch.float32, device=device)

        return torch.cat([top, full], dim=1)

    @staticmethod
    def _crop_ratio(image, top=0.0, bottom=1.0, left=0.0, right=1.0):
        b, ih, iw, c = image.shape
        y0 = int(ih * top)
        y1 = int(ih * bottom)
        x0 = int(iw * left)
        x1 = int(iw * right)
        y1 = max(y1, y0 + 1)
        x1 = max(x1, x0 + 1)
        return image[:, y0:y1, x0:x1, :]

    def _make_strip(self, primary, secondary, row_h, w, device, mode, cells):
        seg_w = w // cells
        slots = []
        for i in range(cells):
            slot = None
            if primary is not None:
                p = primary[:1].to(device)
                b, ph, pw, c = p.shape
                x0 = i * pw // cells
                x1 = (i + 1) * pw // cells
                seg = p[:, :, x0:x1, :]
                if mode == "head_bust":
                    seg = self._crop_ratio(seg, top=0.0, bottom=0.5)
                elif mode == "head_angles":
                    seg = self._crop_ratio(seg, top=0.0, bottom=0.55)
                elif mode == "details":
                    seg = self._crop_ratio(seg, top=0.3, bottom=1.0)
                slot = _fit_into(seg, row_h, seg_w)
            if slot is None and secondary is not None:
                p = secondary[:1].to(device)
                b, ph, pw, c = p.shape
                x0 = i * pw // cells
                x1 = (i + 1) * pw // cells
                slot = _fit_into(p[:, :, x0:x1, :], row_h, seg_w)
            if slot is None:
                slot = torch.zeros((1, row_h, seg_w, 3), dtype=torch.float32, device=device)
            slots.append(slot)
        return torch.cat(slots, dim=2)


NODE_CLASS_MAPPINGS = {
    "NKAIGCCharacterTurnaround": NKAIGCCharacterTurnaround,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NKAIGCCharacterTurnaround": "南光AIGC-短剧角色四视图",
}
